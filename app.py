from flask import Flask, request, jsonify, send_from_directory
from werkzeug.security import check_password_hash
from libsql_client import create_client_sync
import json
import os
import io
import base64
import torch
import numpy as np
from PIL import Image
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TORCH_CACHE = os.path.join(BASE_DIR, ".torch_cache")
if not os.getenv("TORCH_HOME") and os.path.isdir(DEFAULT_TORCH_CACHE):
    os.environ["TORCH_HOME"] = DEFAULT_TORCH_CACHE

from adapter import get_app_now, get_current_shift_window, ShiftNameToShiftCode
from facenet_pytorch import MTCNN, InceptionResnetV1

load_dotenv()

torch.set_num_threads(1)
mtcnn = MTCNN(image_size=160, margin=0, keep_all=False, select_largest=True)
model = InceptionResnetV1(pretrained='vggface2').eval()
Cosine_threshold = float(os.getenv("cos", "0.45"))
MAX_IMAGE_SIDE = int(os.getenv("MAX_IMAGE_SIDE", "640"))

app = Flask(__name__)
DBASE_LINK = os.getenv("DBaseLink")
DBASE_TOKEN = os.getenv("DBaseToken")
ALLOWED_ORIGINS_RAW = os.getenv("ALLOWED_ORIGINS", "*").strip()
ALLOWED_ORIGINS = (
    ["*"]
    if ALLOWED_ORIGINS_RAW == "*"
    else [origin.strip().rstrip("/") for origin in ALLOWED_ORIGINS_RAW.split(",") if origin.strip()]
)


def get_db_client():
    if not DBASE_LINK:
        raise RuntimeError("DBaseLink is not set in environment")
    return create_client_sync(url=DBASE_LINK, auth_token=DBASE_TOKEN)


def create_response(success, message, data=None, status=200):
    return jsonify({
        "success": success,
        "message": message,
        "data": data}), status


def decode_base64_image(image_data):
    try:
        if not image_data or not isinstance(image_data, str):
            return None
        if ',' in image_data:
            image_data = image_data.split(',', 1)[1]
        image_bytes = base64.b64decode(image_data)
        image = Image.open(io.BytesIO(image_bytes)).convert('RGB')
        if max(image.size) > MAX_IMAGE_SIDE:
            image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.LANCZOS)
        return image
    except Exception as e:
        print(f"Error decoding base64 image: {e}")
        return None


def compute_image_embedding(pil_image):
    try:
        face_tensor = mtcnn(pil_image)
        if face_tensor is None:
            return None
        with torch.no_grad():
            emb = model(face_tensor.unsqueeze(0)).squeeze(0).cpu().numpy()
        norm = np.linalg.norm(emb)
        if norm > 0:
            emb = emb / norm
        return emb
    except Exception as e:
        print(f"Error computing face embedding: {e}")
        return None


@app.before_request
def handle_preflight():
    if request.method == 'OPTIONS':
        return ('', 204)


@app.after_request
def add_cors_headers(response):
    if ALLOWED_ORIGINS == ["*"]:
        response.headers['Access-Control-Allow-Origin'] = '*'
    else:
        origin = (request.headers.get('Origin') or '').rstrip('/')
        if origin in ALLOWED_ORIGINS:
            response.headers['Access-Control-Allow-Origin'] = origin
            response.headers['Vary'] = 'Origin'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
    return response


@app.route('/health', methods=['GET'])
@app.route('/api/health', methods=['GET'])
def health():
    return jsonify({"status": "ok"}), 200


@app.route('/')
def index():
    return send_from_directory(BASE_DIR, 'index.html')


@app.route('/Instruction.md')
def instruction():
    return send_from_directory(BASE_DIR, 'Instruction.md')

@app.route('/login', methods=['POST'])
@app.route('/api/login', methods=['POST'])
def login():
    data = request.get_json() or {}
    name = data.get('name', '').strip()
    section = data.get('section', '').strip()
    password = data.get('password', '').strip()
    if not name or not password or not section:
        return create_response(False, "Будь ласка, заповніть ім'я, клас та пароль", status=400)
    
    with get_db_client() as client:
        res = client.execute("SELECT * FROM managers WHERE name = ?", (name,))
        manager = res.rows[0] if res.rows else None
        if not manager:
            return create_response(False, "Вчитель не знайдений", status=404)
        
        manager_dict = dict(zip(res.columns, manager.astuple()))
        key_hash = manager_dict.get('key_hesh') or manager_dict.get('key_hash')
        if not key_hash or not check_password_hash(key_hash, password):
            return create_response(False, "Невірний пароль", status=401)
        
        try:
            shift_code = ShiftNameToShiftCode(section)
        except ValueError as e:
            return create_response(False, str(e), status=400)
        shift_res = client.execute("SELECT * FROM shifts WHERE shift_code = ?", (shift_code,))
        shift = shift_res.rows[0] if shift_res.rows else None
        if not shift:
            return create_response(False, f"{shift_code}Зміна не знайдена в базі даних", status=404)
        
        access_res = client.execute(
            "SELECT * FROM manager_access WHERE shift_id = ? AND manager_id = ?",
            (shift['shift_id'], manager['manager_id'])
        )
        access = access_res.rows[0] if access_res.rows else None
        if not access:
            return create_response(False, "У вчителя немає доступу до даного класу", status=403)
        
        return create_response(True, "Успішний вхід", {
            "name": manager['name'],
            "manager_id": manager['manager_id'],
            "section": section,
            "shift_id": shift['shift_id'],
            "shift_code": shift['shift_code']
        })

@app.route('/register', methods=['POST'])
@app.route('/api/register', methods=['POST'])
def register_user():
    data = request.get_json() or {}
    user_name = data.get('user_name', '').strip()
    shift = data.get('shift', '').strip()
    images = data.get('images', [])
    
    if not user_name:
        return create_response(False, "Укажіть ім'я нового користувача", status=400)
    if not shift:
        return create_response(False, "Не вказано клас", status=400)
    if not isinstance(images, list) or len(images) < 5:
        return create_response(False, "Потрібно 5 фото з різних ракурсів", status=400)
    
    with get_db_client() as client:
        try:
            db_shift_code = ShiftNameToShiftCode(shift)
        except ValueError as e:
            return create_response(False, str(e), status=400)
        shift_res = client.execute("SELECT * FROM shifts WHERE shift_code = ?", (db_shift_code,))
        shift_row = shift_res.rows[0] if shift_res.rows else None
        if not shift_row:
            return create_response(False, f"Класу нема в базі данних", status=404)
        
        embeddings = []
        pose_names = ["вліво", "вправо", "посмішка", "прямо", "брови"]
        for idx in range(5):
            img_b64 = images[idx]
            pil_img = decode_base64_image(img_b64)
            if pil_img is None:
                return create_response(False, f"Не вдалося декодувати фото {idx + 1}", status=400)
            
            emb = compute_image_embedding(pil_img)
            if emb is None:
                pose_desc = pose_names[idx] if idx < len(pose_names) else f"{idx + 1}"
                return create_response(
                    False,
                    f"Обличчя не розпізнано на ракурсі #{idx + 1} ({pose_desc}). Будь ласка, повторіть зйомку.",
                    status=400
                )
            embeddings.append(emb)
        
        avg_emb = np.mean(embeddings, axis=0)
        avg_norm = np.linalg.norm(avg_emb)
        if avg_norm > 0:
            avg_emb = avg_emb / avg_norm
        
        existing_res = client.execute(
            "SELECT user_id, user_name, embedding FROM users WHERE shist_id = ?",
            (shift_row['shift_id'],)
        )
        for eu in existing_res.rows:
            try:
                stored_emb = np.array(json.loads(eu['embedding']), dtype=np.float32)
                stored_norm = np.linalg.norm(stored_emb)
                if stored_norm > 0:
                    stored_emb = stored_emb / stored_norm
                dist = 1.0 - float(np.dot(avg_emb, stored_emb))
                if dist <= Cosine_threshold:
                    return create_response(
                        False,
                        f"Користувач з таким обличчям вже зареєстрований в цьому класі ('{eu['user_name']}')",
                        status=409
                    )
            except Exception as e:
                print(f"Error parsing embedding: {e}")
        
        embedding_json = json.dumps(avg_emb.tolist())

        insert_res = client.execute(
            "INSERT INTO users (user_name, shist_id, embedding) VALUES (?, ?, ?)",
            (user_name, shift_row['shift_id'], embedding_json)
        )
        new_user_id = insert_res.last_insert_rowid
        
        return create_response(True, f"Користувач {user_name} успішно зареєстрований", {
            "user_id": new_user_id,
            "user_name": user_name,
            "shift_id": shift_row['shift_id']
        })

@app.route('/attendance', methods=['POST'])
@app.route('/api/attendance', methods=['POST'])
def attendance():
    data = request.get_json() or {}
    shift = data.get('shift', '').strip()
    image = data.get('image', '')
    manager_id = data.get('manager_id')
    
    if not shift or not image:
        return create_response(False, "Не передані дані зображення або класу", status=400)
    
    with get_db_client() as client:
        try:
            db_shift_code = ShiftNameToShiftCode(shift)
        except ValueError as e:
            return create_response(False, str(e), status=400)
        shift_res = client.execute("SELECT * FROM shifts WHERE shift_code = ?", (db_shift_code,))
        shift_row = shift_res.rows[0] if shift_res.rows else None
        if not shift_row:
            return create_response(False, f"Клас не знайдений в базі", status=404)
        shift_id = shift_row['shift_id']
        
        pil_img = decode_base64_image(image)
        if pil_img is None:
            return create_response(False, "Помилка обробки фото", status=400)
        
        face_emb = compute_image_embedding(pil_img)
        if face_emb is None:
            return create_response(False, "Обличчя не розпізнано", status=400)
        
        users_res = client.execute(
            "SELECT user_id, user_name, embedding FROM users WHERE shist_id = ?",
            (shift_row['shift_id'],)
        )
        users = users_res.rows
        if not users:
            return create_response(False, "Такого користувача немає в базі", status=404)
        
        best_user = None
        min_dist = float('inf')
        
        for u in users:
            try:
                stored_emb = np.array(json.loads(u['embedding']), dtype=np.float32)
                stored_norm = np.linalg.norm(stored_emb)
                if stored_norm > 0:
                    stored_emb = stored_emb / stored_norm
                
                cos_dist = 1.0 - float(np.dot(face_emb, stored_emb))
                if cos_dist < min_dist:
                    min_dist = cos_dist
                    best_user = u
            except Exception as err:
                print(f"Error parsing embedding for user {u['user_id']}: {err}")
        
        if best_user and min_dist <= Cosine_threshold:
            shift_window = get_current_shift_window()
            if not shift_window:
                return create_response(False, "Зараз не час занять за розкладом", status=400)
            start_ts, end_ts = shift_window
            att_res = client.execute(
                "SELECT * FROM attendance WHERE user_id = ? AND shift_id = ? AND timestamp >= ? AND timestamp < ?",
                (best_user['user_id'], shift_id, start_ts, end_ts)
            )
            existing_record = att_res.rows[0] if att_res.rows else None
            
            if existing_record:
                return create_response(True, f"{best_user['user_name']} вже відмічався сьогодні", {
                    "user_id": best_user['user_id'],
                    "user_name": best_user['user_name'],
                    "already_marked": True,
                    "distance": float(min_dist)
                })
            
            now_ts = get_app_now().strftime('%Y-%m-%d %H:%M:%S')
            try:
                client.execute(
                    "INSERT INTO attendance (user_id, timestamp, manager_id, shift_id) VALUES (?, ?, ?, ?)",
                    (best_user['user_id'], now_ts, manager_id, shift_id)
                )
            except Exception as e:
                print(f"Error inserting attendance: {e}")
                print(e)
                return create_response(
                    False,
                    "Не вдалося зберегти відвідування",
                    status=500
                    
                )
            
            return create_response(True, f"Вітаємо, {best_user['user_name']}!", {
                "user_id": best_user['user_id'],
                "user_name": best_user['user_name'],
                "already_marked": False,
                "distance": float(min_dist)
            })
        else:
            return create_response(False, "Такого користувача немає в базі", {
                "distance": float(min_dist) if min_dist != float('inf') else None
            }, status=404)

if __name__ == '__main__':
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)