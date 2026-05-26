from flask import Flask, Response, send_from_directory, request, redirect, url_for, session, render_template, g
from werkzeug.security import generate_password_hash, check_password_hash
from picamera2 import Picamera2
from PIL import Image, ImageDraw, ImageFont
import io
import threading
import subprocess
import time
import os
import secrets
import json
import logging
import shutil
import smtplib
import atexit
import signal
import prctl
from picamera2.outputs import FfmpegOutput
from picamera2.outputs.output import Output
from picamera2.encoders import H264Encoder
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.image import MIMEImage
import numpy as np

app = Flask(__name__)

# =========================================
# SYSTEM CONFIG & DIRECTORIES
# =========================================

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
INSTANCE_DIR = os.getenv('CCTV_INSTANCE_DIR', os.path.join(PROJECT_DIR, 'instance'))
INSTANCE_CONFIG_PATH = os.path.join(INSTANCE_DIR, 'config.json')
LEGACY_SECRET_KEY_PATH = os.path.join(PROJECT_DIR, '.flask_secret_key')
LEGACY_PASSWORD_HASH_PATH = os.path.join(PROJECT_DIR, '.password_hash')
LEGACY_WATERMARK_TEXT_PATH = os.path.join(PROJECT_DIR, '.watermark_text')
LEGACY_MOTION_CONFIG_PATH = os.path.join(PROJECT_DIR, '.motion_config.json')
SECRET_KEY_PATH = os.path.join(INSTANCE_DIR, 'flask_secret_key')
PASSWORD_HASH_PATH = os.path.join(INSTANCE_DIR, 'password_hash')
WATERMARK_TEXT_FILE = os.path.join(INSTANCE_DIR, 'watermark_text.txt')
MOTION_CONFIG_PATH = os.path.join(INSTANCE_DIR, 'motion_config.json')
GENERATED_PASSWORD_PATH = os.path.join(INSTANCE_DIR, 'generated_password.txt')


def read_optional_file(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path, 'r') as f:
            value = f.read().strip()
            return value or None
    except Exception:
        return None


LEGACY_WATERMARK_TEXT = read_optional_file(LEGACY_WATERMARK_TEXT_PATH)
DEFAULT_INSTANCE_CONFIG = {
    "app_name": "Home CCTV",
    "watermark_text": "Home CCTV",
    "video_fps": 30,
    "max_storage_gb": 50,
    "data_dir": os.path.join(INSTANCE_DIR, 'data')
}


def load_instance_config():
    if not os.path.exists(INSTANCE_CONFIG_PATH):
        return DEFAULT_INSTANCE_CONFIG.copy()
    try:
        with open(INSTANCE_CONFIG_PATH, 'r') as f:
            loaded = json.load(f)
    except Exception as e:
        logging.warning(f"Could not read instance config: {e}")
        return DEFAULT_INSTANCE_CONFIG.copy()

    config = DEFAULT_INSTANCE_CONFIG.copy()
    if isinstance(loaded, dict):
        config.update(loaded)
    return config


def resolve_config_path(path_value, fallback):
    if not path_value:
        return fallback
    if os.path.isabs(path_value):
        return path_value
    return os.path.join(PROJECT_DIR, path_value)


INSTANCE_CONFIG = load_instance_config()
APP_NAME = os.getenv(
    'CCTV_APP_NAME',
    INSTANCE_CONFIG.get('app_name') or LEGACY_WATERMARK_TEXT or DEFAULT_INSTANCE_CONFIG['app_name']
)
WATERMARK_TEXT = os.getenv(
    'CCTV_WATERMARK_TEXT',
    INSTANCE_CONFIG.get('watermark_text') or LEGACY_WATERMARK_TEXT or APP_NAME
)
DATA_DIR = resolve_config_path(
    os.getenv('CCTV_DATA_DIR', INSTANCE_CONFIG.get('data_dir', DEFAULT_INSTANCE_CONFIG['data_dir'])),
    DEFAULT_INSTANCE_CONFIG['data_dir']
)
VIDEO_FPS = float(os.getenv('CCTV_VIDEO_FPS', INSTANCE_CONFIG.get('video_fps', 30)))
RECORDINGS_DIR = os.path.join(DATA_DIR, 'recordings')
TIMELAPSE_DIR = os.path.join(DATA_DIR, 'timelapse')
TIMELAPSE_FRAMES_DIR = os.path.join(DATA_DIR, 'timelapse_frames')
MOTIONS_DIR = os.path.join(DATA_DIR, 'motions')
SEEK_CACHE_DIR = os.path.join(DATA_DIR, 'seek_cache')
MAX_STORAGE_GB = int(os.getenv('CCTV_MAX_STORAGE_GB', INSTANCE_CONFIG.get('max_storage_gb', 50)))
MAX_STORAGE_BYTES = MAX_STORAGE_GB * 1024 * 1024 * 1024
TIMELAPSE_DELETE_AGE_SECONDS = 24 * 60 * 60
MOTION_CLIP_SECONDS = 30
MOTION_CLIP_FPS = 5
WATERMARK_FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
WATERMARK_MARGIN = 18
LIVE_WATERMARK_FONT_SIZE = 34
LIVE_TIMESTAMP_FONT_SIZE = 22
RECORDING_WATERMARK_FONT_SIZE = 36
RECORDING_TIMESTAMP_FONT_SIZE = 24
WATERMARK_STROKE_WIDTH = 2
CONTRAST_THRESHOLD = 128
AUDIO_ENABLED = os.getenv('CCTV_AUDIO_ENABLED', 'true').lower() == 'true'
AUDIO_DEVICE = os.getenv('CCTV_AUDIO_DEVICE', 'default')
AUDIO_INPUT_FORMAT = os.getenv('CCTV_AUDIO_INPUT_FORMAT', 'alsa')
AUDIO_SAMPLE_RATE = int(os.getenv('CCTV_AUDIO_SAMPLE_RATE', '48000'))
AUDIO_BITRATE = int(os.getenv('CCTV_AUDIO_BITRATE', '128000'))
AUDIO_SYNC = float(os.getenv('CCTV_AUDIO_SYNC', '-0.3'))
AUDIO_STREAM_BITRATE = os.getenv('CCTV_AUDIO_STREAM_BITRATE', '96k')


def format_fps_label(fps_value):
    if float(fps_value).is_integer():
        return f"{int(fps_value)} FPS"
    return f"{fps_value:.1f} FPS"


VIDEO_FPS_LABEL = format_fps_label(VIDEO_FPS)

os.makedirs(INSTANCE_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(RECORDINGS_DIR, exist_ok=True)
os.makedirs(TIMELAPSE_DIR, exist_ok=True)
os.makedirs(TIMELAPSE_FRAMES_DIR, exist_ok=True)
os.makedirs(MOTIONS_DIR, exist_ok=True)
os.makedirs(SEEK_CACHE_DIR, exist_ok=True)

try:
    with open(WATERMARK_TEXT_FILE, 'w') as f:
        f.write(WATERMARK_TEXT)
except Exception as e:
    logging.warning(f"Could not save watermark text file: {e}")

# =========================================
# SECURITY CONFIGURATION
# =========================================

def read_first_existing(paths):
    for path in paths:
        if not path or not os.path.exists(path):
            continue
        try:
            with open(path, 'r') as f:
                value = f.read().strip()
                if value:
                    return value
        except Exception:
            continue
    return None


# Securely resolve flask secret key from environment or local file
def get_secret_key():
    if os.getenv('FLASK_SECRET_KEY'):
        return os.getenv('FLASK_SECRET_KEY')
    config_secret = INSTANCE_CONFIG.get('flask_secret_key')
    if config_secret:
        return config_secret
    existing_secret = read_first_existing([SECRET_KEY_PATH, LEGACY_SECRET_KEY_PATH])
    if existing_secret:
        return existing_secret
    new_key = secrets.token_hex(32)
    try:
        with open(SECRET_KEY_PATH, 'w') as f:
            f.write(new_key)
    except Exception as e:
        logging.warning(f"Could not save secret key to file: {e}. Using ephemeral.")
    return new_key

app.secret_key = get_secret_key()

def write_generated_password(password):
    try:
        with open(GENERATED_PASSWORD_PATH, 'w') as f:
            f.write(password)
    except Exception as e:
        logging.warning(f"Could not write generated password file: {e}")


# Securely resolve password hash from environment, config, or local file
def get_password_hash():
    env_hash = os.getenv('CCTV_PASSWORD_HASH')
    if env_hash:
        return env_hash

    env_password = os.getenv('CCTV_PASSWORD')
    if env_password:
        return generate_password_hash(env_password)

    config_hash = INSTANCE_CONFIG.get('password_hash')
    if config_hash:
        return config_hash

    config_password = INSTANCE_CONFIG.get('password')
    if config_password:
        return generate_password_hash(config_password)

    saved_hash = read_first_existing([PASSWORD_HASH_PATH, LEGACY_PASSWORD_HASH_PATH])
    if saved_hash:
        return saved_hash

    generated_password = secrets.token_urlsafe(12)
    generated_hash = generate_password_hash(generated_password)
    try:
        with open(PASSWORD_HASH_PATH, 'w') as f:
            f.write(generated_hash)
        write_generated_password(generated_password)
        logging.warning(
            "No CCTV password configured. Generated a one-time password and saved it to %s",
            GENERATED_PASSWORD_PATH
        )
    except Exception as e:
        logging.warning(f"Could not persist generated password hash: {e}")
    return generated_hash

PASSWORD_HASH = get_password_hash()

# Hardening session cookies
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=os.getenv('FLASK_COOKIE_SECURE', 'False').lower() == 'true'
)

# CSRF Protection
def generate_csrf_token():
    if '_csrf_token' not in session:
        session['_csrf_token'] = secrets.token_hex(32)
    return session['_csrf_token']

app.jinja_env.globals['csrf_token'] = generate_csrf_token

@app.before_request
def csrf_protect():
    if request.method in ["POST", "PUT", "DELETE", "PATCH"]:
        token = (
            request.form.get('_csrf_token') or
            request.headers.get('X-CSRFToken') or
            request.headers.get('X-CSRF-Token')
        )
        session_token = session.get('_csrf_token')
        if not token or not session_token or token != session_token:
            return "CSRF Token missing or invalid", 400

# CSP Script Nonce
@app.before_request
def set_nonce():
    g.nonce = secrets.token_hex(16)


@app.context_processor
def inject_template_globals():
    return {"app_name": APP_NAME}

# Security Response Headers
@app.after_request
def add_security_headers(response):
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    
    nonce = getattr(g, 'nonce', '')
    if nonce:
        response.headers['Content-Security-Policy'] = (
            f"default-src 'self'; "
            f"script-src 'self' 'nonce-{nonce}'; "
            f"style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            f"font-src https://fonts.gstatic.com; "
            f"img-src 'self' data:; "
            f"media-src 'self';"
        )
    else:
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src https://fonts.gstatic.com; "
            "img-src 'self' data:; "
            "media-src 'self';"
        )
    return response

# Login required decorator
def login_required(func):
    def wrapper(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return func(*args, **kwargs)
    wrapper.__name__ = func.__name__
    return wrapper


# =========================================
# LOGIN / LOGOUT
# =========================================

@app.route('/login', methods=['GET', 'POST'])
def login():
    error = ""
    if request.method == 'POST':
        password = request.form.get('password')
        if check_password_hash(PASSWORD_HASH, password):
            session['logged_in'] = True
            session.modified = True
            return redirect(url_for('index'))
        else:
            error = "Wrong password"
    return render_template('login.html', error=error)


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))





# =========================================
# CAMERA SETUP
# =========================================


# Updated camera setup with continuous frame caching
picam2 = Picamera2()
config = picam2.create_video_configuration(main={"size": (1920, 1080)})
picam2.configure(config)
picam2.start()

def get_folder_size(path):
    total = 0
    for entry in os.scandir(path):
        if entry.is_file():
            total += entry.stat().st_size
        elif entry.is_dir():
            total += get_folder_size(entry.path)
    return total

def get_total_storage_size():
    return sum(
        get_folder_size(path)
        for path in (RECORDINGS_DIR, TIMELAPSE_DIR, TIMELAPSE_FRAMES_DIR, MOTIONS_DIR, SEEK_CACHE_DIR)
    )

def list_storage_files(directory, extensions=None):
    files = []
    for entry in os.scandir(directory):
        if not entry.is_file():
            continue
        if extensions and not entry.name.lower().endswith(extensions):
            continue
        files.append(entry.path)
    return files

def parse_recording_time(filename):
    try:
        return time.mktime(time.strptime(filename[:19], "%Y-%m-%d_%H-%M-%S"))
    except (TypeError, ValueError):
        return None

def get_timeline_context(recordings):
    recording_times = [
        parsed for parsed in (parse_recording_time(name) for name in recordings)
        if parsed is not None
    ]
    if not recording_times:
        return {
            "timeline_max": 0,
            "timeline_value": 0,
            "timeline_earliest_label": "No Clips"
        }
    oldest = min(recording_times)
    return {
        "timeline_max": max(0, round(time.time() - oldest, 1)),
        "timeline_value": max(0, round(time.time() - oldest, 1)),
        "timeline_earliest_label": time.strftime(
            "%b %d, %Y, %I:%M:%S %p",
            time.localtime(oldest)
        )
    }

def delete_files_until_under_limit(files, total_size):
    files = sorted(files, key=os.path.getmtime)
    while total_size > MAX_STORAGE_BYTES and files:
        oldest = files.pop(0)
        try:
            size = os.path.getsize(oldest)
            print("Deleting:", oldest)
            os.remove(oldest)
            total_size -= size
        except FileNotFoundError:
            pass
    return total_size

def cleanup_storage_once():
    total_size = get_total_storage_size()
    print(f"Total CCTV Storage: {total_size / (1024**3):.2f} GB")
    if total_size <= MAX_STORAGE_BYTES:
        return

    now = time.time()
    timelapse_files = (
        list_storage_files(TIMELAPSE_FRAMES_DIR, ('.jpg', '.jpeg')) +
        list_storage_files(TIMELAPSE_DIR, ('.mov', '.mp4'))
    )
    old_timelapse_files = [
        path for path in timelapse_files
        if os.path.getmtime(path) <= now - TIMELAPSE_DELETE_AGE_SECONDS
    ]
    total_size = delete_files_until_under_limit(old_timelapse_files, total_size)
    if total_size <= MAX_STORAGE_BYTES:
        return

    recording_files = list_storage_files(RECORDINGS_DIR, ('.mov', '.mp4'))
    motion_files = list_storage_files(MOTIONS_DIR, ('.jpg', '.jpeg', '.mov', '.mp4'))
    seek_cache_files = list_storage_files(SEEK_CACHE_DIR, ('.mov', '.mp4'))
    total_size = delete_files_until_under_limit(
        recording_files + timelapse_files + motion_files + seek_cache_files,
        total_size
    )

recording_audio_available = AUDIO_ENABLED

class FlexibleFfmpegOutput(FfmpegOutput):
    def start(self):
        general_options = ['-loglevel', 'warning', '-y']
        video_input = [
            '-use_wallclock_as_timestamps', '1',
            '-thread_queue_size', '64',
            '-i', '-'
        ]
        video_codec = []
        audio_input = []
        audio_codec = []
        if self.audio:
            audio_input = [
                '-itsoffset', str(self.audio_sync),
                '-f', AUDIO_INPUT_FORMAT,
                '-sample_rate', str(self.audio_samplerate),
                '-thread_queue_size', '1024',
                '-i', self.audio_device
            ]
            audio_codec = [
                '-b:a', str(self.audio_bitrate),
                '-c:a', self.audio_codec
            ]
            if self.audio_filter:
                audio_codec.extend(['-af', self.audio_filter])

        command = (
            ['ffmpeg'] + general_options + audio_input + video_input +
            audio_codec + video_codec + self.output_filename.split()
        )
        self.ffmpeg = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            preexec_fn=lambda: prctl.set_pdeathsig(signal.SIGKILL)
        )
        Output.start(self)

def build_recording_output_args(filepath, include_audio):
    timestamp_text = "%{localtime\\:%Y-%m-%d_%H\\\\\\:%M\\\\\\:%S}"
    watermark_filter = (
        f"drawtext=fontfile={WATERMARK_FONT_PATH}"
        f":textfile={WATERMARK_TEXT_FILE}"
        f":x={WATERMARK_MARGIN}:y={WATERMARK_MARGIN}"
        f":fontcolor=white:fontsize={RECORDING_WATERMARK_FONT_SIZE}"
        f":borderw={WATERMARK_STROKE_WIDTH}:bordercolor=black"
    )
    fps_filter = (
        f"drawtext=fontfile={WATERMARK_FONT_PATH}"
        f":text='{VIDEO_FPS_LABEL}'"
        f":x={WATERMARK_MARGIN}:y={WATERMARK_MARGIN + RECORDING_WATERMARK_FONT_SIZE + 8}"
        f":fontcolor=white:fontsize={RECORDING_TIMESTAMP_FONT_SIZE}"
        f":borderw={WATERMARK_STROKE_WIDTH}:bordercolor=black"
    )
    timestamp_filter = (
        f"drawtext=fontfile={WATERMARK_FONT_PATH}"
        f":text='{timestamp_text}'"
        f":x=w-tw-{WATERMARK_MARGIN}:y=h-th-{WATERMARK_MARGIN}"
        f":fontcolor=white:fontsize={RECORDING_TIMESTAMP_FONT_SIZE}"
        f":borderw={WATERMARK_STROKE_WIDTH}:bordercolor=black"
    )
    drawtext_filter = f"{watermark_filter},{fps_filter},{timestamp_filter}"
    video_input_index = 1 if include_audio else 0
    audio_map = "-map 0:a? " if include_audio else ""
    return (
        f"-filter_complex [{video_input_index}:v]{drawtext_filter}[v] "
        f"-map [v] {audio_map}"
        "-c:v libx264 -preset ultrafast -tune zerolatency "
        "-g 30 -keyint_min 30 -sc_threshold 0 -pix_fmt yuv420p "
        f"-movflags +faststart {filepath}"
    )

def record_loop():
    global recording_audio_available
    while True:
        try:
            # Use YYYY-MM-DD_HH-MM-SS format so the frontend JS can parse the timestamp
            timestamp = time.strftime("%Y-%m-%d_%H-%M-%S")
            filename = f"{timestamp}.mp4"
            filepath = os.path.join(RECORDINGS_DIR, filename)
            # Start recording using H264 encoder and FFmpeg output (MOV container)
            encoder = H264Encoder()
            output = FlexibleFfmpegOutput(
                build_recording_output_args(filepath, recording_audio_available),
                audio=recording_audio_available,
                audio_device=AUDIO_DEVICE,
                audio_sync=AUDIO_SYNC,
                audio_samplerate=AUDIO_SAMPLE_RATE,
                audio_codec='aac',
                audio_bitrate=AUDIO_BITRATE
            )
            def mark_audio_broken(error):
                global recording_audio_available
                app.logger.error(f"Recording FFmpeg output error: {error}")
                if recording_audio_available:
                    recording_audio_available = False
                    app.logger.warning("Disabling recording audio until the app restarts.")
            output.error_callback = mark_audio_broken
            picam2.start_recording(encoder, output)
            time.sleep(30)  # record for 30 seconds
            picam2.stop_recording()
            cleanup_storage_once()
        except Exception as e:
            app.logger.error(f"Record loop error: {e}")
            time.sleep(5)

# Global frame cache
latest_frame = None
frame_lock = threading.Lock()

# Continuous capture thread
def camera_loop():
    global latest_frame
    while True:
        try:
            frame = picam2.capture_array()
            with frame_lock:
                latest_frame = frame
        except Exception as e:
            app.logger.error(f"Camera loop error: {e}")
            time.sleep(1)
        # Slight delay to avoid hogging CPU
        time.sleep(0.01)

# Start camera loop thread
threading.Thread(target=camera_loop, daemon=True).start()
threading.Thread(target=record_loop, daemon=True).start()  # enabled recording loop

# =========================================
# LIVE STREAM
# =========================================


# Load a font for the live overlays (fall back to default if not found)
try:
    _live_watermark_font = ImageFont.truetype(
        WATERMARK_FONT_PATH, LIVE_WATERMARK_FONT_SIZE
    )
    _live_timestamp_font = ImageFont.truetype(
        WATERMARK_FONT_PATH, LIVE_TIMESTAMP_FONT_SIZE
    )
except Exception:
    _live_watermark_font = ImageFont.load_default()
    _live_timestamp_font = ImageFont.load_default()

def get_text_size(draw, text, font):
    try:
        bbox = draw.textbbox((0, 0), text, font=font)
        return bbox[2] - bbox[0], bbox[3] - bbox[1]
    except AttributeError:
        return draw.textsize(text, font=font)

def get_contrast_colors(img, x, y, width, height):
    x1 = max(int(x), 0)
    y1 = max(int(y), 0)
    x2 = min(int(x + width), img.width)
    y2 = min(int(y + height), img.height)
    crop = np.array(img.crop((x1, y1, x2, y2)).convert("RGB"))
    if crop.size == 0:
        return (255, 255, 255), (0, 0, 0)

    luminance = (
        0.299 * crop[:, :, 0] +
        0.587 * crop[:, :, 1] +
        0.114 * crop[:, :, 2]
    )
    if float(np.mean(luminance)) < CONTRAST_THRESHOLD:
        return (255, 255, 255), (0, 0, 0)
    return (0, 0, 0), (255, 255, 255)

def draw_contrast_text(img, text, x, y, font):
    draw = ImageDraw.Draw(img)
    tw, th = get_text_size(draw, text, font)
    fill, stroke_fill = get_contrast_colors(img, x, y, tw, th)
    try:
        draw.text(
            (x, y),
            text,
            font=font,
            fill=fill,
            stroke_width=WATERMARK_STROKE_WIDTH,
            stroke_fill=stroke_fill
        )
    except TypeError:
        draw.text((x, y), text, font=font, fill=fill)
    return tw, th

# Updated generate function to stream from cached frame with datetime watermark
def generate():
    while True:
        with frame_lock:
            if latest_frame is None:
                continue
            frame = latest_frame.copy()
        img = Image.fromarray(frame).convert("RGB")

        # Burn identity watermark onto the frame (top-left).
        draw_contrast_text(
            img,
            WATERMARK_TEXT,
            WATERMARK_MARGIN,
            WATERMARK_MARGIN,
            _live_watermark_font
        )

        draw_contrast_text(
            img,
            VIDEO_FPS_LABEL,
            WATERMARK_MARGIN,
            WATERMARK_MARGIN + LIVE_WATERMARK_FONT_SIZE + 8,
            _live_timestamp_font
        )

        # Burn current date-time onto the frame (bottom-right).
        ts = time.strftime("%Y-%m-%d  %H:%M:%S")
        draw = ImageDraw.Draw(img)
        tw, th = get_text_size(draw, ts, _live_timestamp_font)
        draw_contrast_text(
            img,
            ts,
            img.width - tw - WATERMARK_MARGIN,
            img.height - th - WATERMARK_MARGIN,
            _live_timestamp_font
        )

        buf = io.BytesIO()
        img.save(buf, format='JPEG', quality=80)
        frame_bytes = buf.getvalue()
        yield (
            b'--frame\r\n'
            b'Content-Type: image/jpeg\r\n\r\n'
            + frame_bytes +
            b'\r\n'
        )

live_audio_processes = set()
live_audio_lock = threading.Lock()

def stop_live_audio_processes():
    with live_audio_lock:
        processes = list(live_audio_processes)
        live_audio_processes.clear()
    for proc in processes:
        try:
            proc.terminate()
        except Exception:
            pass

atexit.register(stop_live_audio_processes)

def generate_audio():
    if not AUDIO_ENABLED:
        return

    cmd = [
        'ffmpeg',
        '-hide_banner',
        '-loglevel', 'warning',
        '-f', AUDIO_INPUT_FORMAT,
        '-sample_rate', str(AUDIO_SAMPLE_RATE),
        '-i', AUDIO_DEVICE,
        '-vn',
        '-codec:a', 'libmp3lame',
        '-b:a', AUDIO_STREAM_BITRATE,
        '-f', 'mp3',
        'pipe:1'
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    with live_audio_lock:
        live_audio_processes.add(proc)

    try:
        while True:
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            yield chunk
    finally:
        with live_audio_lock:
            live_audio_processes.discard(proc)
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=1)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass



# =========================================
# RECORDING LOOP
# =========================================
# Motion detection configuration
DEFAULT_MOTION_CONFIG = {
    "enabled": False,
    "sensitivity": 20,
    "zone": None,  # [x1, y1, x2, y2] percentages
    "smtp": {
        "host": "",
        "port": 587,
        "sender": "",
        "password": "",
        "receiver": ""
    },
    "last_alert": 0
}

def load_motion_config():
    motion_config_path = MOTION_CONFIG_PATH if os.path.exists(MOTION_CONFIG_PATH) else LEGACY_MOTION_CONFIG_PATH
    if os.path.exists(motion_config_path):
        try:
            with open(motion_config_path, 'r') as f:
                cfg = json.load(f)
                return cfg
        except Exception as e:
            app.logger.error(f"Failed to load motion config: {e}")
    return DEFAULT_MOTION_CONFIG.copy()

def save_motion_config(cfg):
    try:
        with open(MOTION_CONFIG_PATH, 'w') as f:
            json.dump(cfg, f, indent=2)
    except Exception as e:
        app.logger.error(f"Failed to save motion config: {e}")

motion_config = load_motion_config()

# Motion detection thread
prev_crop = None
alert_cooldown = 60  # seconds
motion_recording_active = False
motion_recording_lock = threading.Lock()

def normalize_motion_zone(zone):
    if not zone or len(zone) != 4:
        return [0, 0, 100, 100]
    try:
        x1, y1, x2, y2 = [float(v) for v in zone]
    except (TypeError, ValueError):
        return [0, 0, 100, 100]
    x1 = max(0, min(100, x1))
    y1 = max(0, min(100, y1))
    x2 = max(0, min(100, x2))
    y2 = max(0, min(100, y2))
    left, right = sorted([x1, x2])
    top, bottom = sorted([y1, y2])
    if right - left < 1 or bottom - top < 1:
        return [0, 0, 100, 100]
    return [round(left, 2), round(top, 2), round(right, 2), round(bottom, 2)]

def motion_event_name():
    return f"motion_{time.strftime('%Y-%m-%d_%H-%M-%S')}"

def list_motion_events(limit=8):
    events = []
    snapshots = sorted(
        [
            f for f in os.listdir(MOTIONS_DIR)
            if f.lower().endswith(('.jpg', '.jpeg'))
        ],
        reverse=True
    )
    for snapshot in snapshots[:limit]:
        base, _ = os.path.splitext(snapshot)
        video = f"{base}.mp4"
        events.append({
            "snapshot": snapshot,
            "video": video if os.path.exists(os.path.join(MOTIONS_DIR, video)) else None,
            "label": base.replace('motion_', '').replace('_', ' ')
        })
    return events

def capture_motion_clip(event_base):
    global motion_recording_active
    video_path = os.path.join(MOTIONS_DIR, f"{event_base}.mp4")
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        app.logger.warning('FFmpeg not found in PATH. Motion clip generation skipped.')
        with motion_recording_lock:
            motion_recording_active = False
        return

    cmd = [
        ffmpeg,
        '-hide_banner',
        '-loglevel', 'warning',
        '-y',
        '-f', 'image2pipe',
        '-framerate', str(MOTION_CLIP_FPS),
        '-i', '-',
        '-c:v', 'libx264',
        '-pix_fmt', 'yuv420p',
        '-movflags', '+faststart',
        video_path
    ]
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        frame_count = MOTION_CLIP_SECONDS * MOTION_CLIP_FPS
        frame_delay = 1 / MOTION_CLIP_FPS
        for _ in range(frame_count):
            with frame_lock:
                if latest_frame is None:
                    time.sleep(frame_delay)
                    continue
                frame = latest_frame.copy()
            img = Image.fromarray(frame).convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format='JPEG', quality=85)
            proc.stdin.write(buf.getvalue())
            proc.stdin.flush()
            time.sleep(frame_delay)
        proc.stdin.close()
        proc.wait(timeout=10)
    except Exception as e:
        app.logger.error(f'Failed to save motion clip: {e}')
        if proc:
            try:
                proc.kill()
            except Exception:
                pass
    finally:
        with motion_recording_lock:
            motion_recording_active = False
        cleanup_storage_once()

def start_motion_event(snapshot_img):
    global motion_recording_active
    with motion_recording_lock:
        if motion_recording_active:
            return False
        motion_recording_active = True

    event_base = motion_event_name()
    snapshot_path = os.path.join(MOTIONS_DIR, f"{event_base}.jpg")
    try:
        snapshot_img.save(snapshot_path, quality=90)
    except Exception as e:
        app.logger.error(f'Failed to save motion snapshot: {e}')
    threading.Thread(target=capture_motion_clip, args=(event_base,), daemon=True).start()
    return True

def process_motion_detection():
    global prev_crop, motion_config
    while True:
        if not motion_config.get('enabled'):
            prev_crop = None
            time.sleep(1)
            continue
        zone = normalize_motion_zone(motion_config.get('zone'))
        with frame_lock:
            if latest_frame is None:
                time.sleep(0.1)
                continue
            frame = latest_frame.copy()
        h, w, _ = frame.shape
        x1, y1, x2, y2 = [int(v / 100 * dim) for v, dim in zip(zone, (w, h, w, h))]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w, x2), min(h, y2)
        if x2 <= x1 or y2 <= y1:
            prev_crop = None
            time.sleep(0.2)
            continue
        crop = frame[y1:y2, x1:x2]
        gray = np.mean(crop, axis=2).astype(np.uint8)
        small = Image.fromarray(gray).resize((64, 64))
        small_arr = np.array(small, dtype=np.float32)
        if prev_crop is not None:
            diff = np.mean(np.abs(small_arr - prev_crop))
            if diff > motion_config.get('sensitivity', 20):
                now = time.time()
                before_img = Image.fromarray(crop)
                start_motion_event(Image.fromarray(frame).convert("RGB"))
                if now - motion_config.get('last_alert', 0) > alert_cooldown:
                    # wait short period and capture after
                    time.sleep(2)
                    with frame_lock:
                        after_frame = latest_frame.copy()
                    after_crop = after_frame[y1:y2, x1:x2]
                    after_img = Image.fromarray(after_crop)
                    # Send email async
                    threading.Thread(target=send_motion_email, args=(before_img, after_img), daemon=True).start()
                    motion_config['last_alert'] = now
                    save_motion_config(motion_config)
        prev_crop = small_arr
        time.sleep(0.2)

threading.Thread(target=process_motion_detection, daemon=True).start()


# =========================================
# TIMELAPSE CAPTURE
# =========================================

def save_timelapse_frame(frame):
    img = Image.fromarray(frame).convert("RGB")

    filename = time.strftime("%Y-%m-%d_%H-%M-%S.jpg")
    filepath = os.path.join(TIMELAPSE_FRAMES_DIR, filename)
    if os.path.exists(filepath):
        base, ext = os.path.splitext(filename)
        filepath = os.path.join(
            TIMELAPSE_FRAMES_DIR,
            f"{base}_{int((time.time() % 1) * 1000):03d}{ext}"
        )

    img.save(filepath, quality=90)
    return filepath


def list_timelapse_frames():
    return sorted([
        f for f in os.listdir(TIMELAPSE_FRAMES_DIR)
        if f.lower().endswith(('.jpg', '.jpeg'))
    ])


def capture_timelapse_frames():
    while True:
        try:
            with frame_lock:
                frame = latest_frame.copy() if latest_frame is not None else None
            if frame is not None:
                filepath = save_timelapse_frame(frame)
                print("Saved timelapse frame:", filepath)
        except Exception as e:
            app.logger.error(f"Timelapse frame capture error: {e}")

        time.sleep(180)


threading.Thread(target=capture_timelapse_frames, daemon=True).start()



# Email alert function
def send_motion_email(before_img, after_img):
    cfg = motion_config.get('smtp', {})
    if not all([cfg.get('host'), cfg.get('sender'), cfg.get('receiver'), cfg.get('password')]):
        app.logger.warning('SMTP configuration incomplete, cannot send email')
        return
    try:
        msg = MIMEMultipart('related')
        msg['Subject'] = 'Motion Detected Alert'
        msg['From'] = cfg['sender']
        msg['To'] = cfg['receiver']
        html = """<html><body><h3>Motion Detected</h3><p>Before:</p><img src='cid:before'><p>After:</p><img src='cid:after'></body></html>"""
        msg.attach(MIMEText(html, 'html'))
        # Attach images
        buf_before = io.BytesIO()
        before_img.save(buf_before, format='JPEG')
        buf_before.seek(0)
        mime_before = MIMEImage(buf_before.read(), name='before.jpg')
        mime_before.add_header('Content-ID', '<before>')
        msg.attach(mime_before)
        buf_after = io.BytesIO()
        after_img.save(buf_after, format='JPEG')
        buf_after.seek(0)
        mime_after = MIMEImage(buf_after.read(), name='after.jpg')
        mime_after.add_header('Content-ID', '<after>')
        msg.attach(mime_after)
        # Send via TLS
        with smtplib.SMTP(cfg['host'], int(cfg.get('port', 587))) as server:
            server.starttls()
            server.login(cfg['sender'], cfg['password'])
            server.send_message(msg)
        app.logger.info('Motion alert email sent')
    except Exception as e:
        app.logger.error(f'Failed to send motion email: {e}')


def cleanup_storage():
    while True:
        try:
            cleanup_storage_once()
            time.sleep(300)
        except Exception as e:
            print(e)
            time.sleep(60)


# =========================================
# ROUTES (PROTECTED)
# =========================================

@app.route('/')
@login_required
def index():
    recordings = sorted([
        f for f in os.listdir(RECORDINGS_DIR)
        if f.endswith('.mov') or f.endswith('.mp4')
    ], reverse=True)
    max_index = max(len(recordings) - 1, 0)
    timeline_context = get_timeline_context(recordings)
    app_js_path = os.path.join(PROJECT_DIR, 'static', 'js', 'app.js')
    app_js_version = int(os.path.getmtime(app_js_path)) if os.path.exists(app_js_path) else int(time.time())
    timelapse_frame_count = len([
        f for f in os.listdir(TIMELAPSE_FRAMES_DIR)
        if f.endswith(".jpg")
    ])
    return render_template(
        'index.html',
        recordings=recordings,
        max_index=max_index,
        app_js_version=app_js_version,
        **timeline_context,
        timelapse_frame_count=timelapse_frame_count,
        motion_events=list_motion_events()
    )


@app.route('/video')
@login_required
def video():
    return Response(
        generate(),
        mimetype='multipart/x-mixed-replace; boundary=frame'
    )

@app.route('/audio')
@login_required
def audio():
    if not AUDIO_ENABLED:
        return "Audio capture is disabled.", 503
    return Response(generate_audio(), mimetype='audio/mpeg')


@app.route('/recordings/<path:filename>')
@login_required
def recordings(filename):
    # Sanitize path to prevent directory traversal
    filename = os.path.basename(filename)
    return send_from_directory(RECORDINGS_DIR, filename)

@app.route('/recordings_seek/<path:filename>')
@login_required
def recordings_seek(filename):
    filename = os.path.basename(filename)
    source_path = os.path.join(RECORDINGS_DIR, filename)
    if not os.path.exists(source_path):
        return "Recording not found.", 404

    try:
        offset = max(0, float(request.args.get('t', '0')))
    except ValueError:
        offset = 0

    base, _ = os.path.splitext(filename)
    offset_key = int(round(offset * 10))
    cache_name = f"{base}_seek_{offset_key}.mp4"
    cache_path = os.path.join(SEEK_CACHE_DIR, cache_name)
    if not os.path.exists(cache_path) or os.path.getsize(cache_path) == 0:
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            return "FFmpeg unavailable.", 500
        tmp_path = f"{cache_path}.tmp"
        duration = max(1, 30 - offset)
        cmd = [
            ffmpeg,
            '-hide_banner',
            '-loglevel', 'warning',
            '-y',
            '-i', source_path,
            '-ss', f"{offset:.3f}",
            '-t', f"{duration:.3f}",
            '-map', '0:v:0',
            '-map', '0:a?',
            '-c:v', 'libx264',
            '-preset', 'ultrafast',
            '-tune', 'zerolatency',
            '-g', '30',
            '-keyint_min', '30',
            '-sc_threshold', '0',
            '-pix_fmt', 'yuv420p',
            '-c:a', 'aac',
            '-movflags', '+faststart',
            tmp_path
        ]
        try:
            subprocess.run(cmd, check=True, timeout=30)
            os.replace(tmp_path, cache_path)
        except Exception as e:
            app.logger.error(f"Failed to create seekable recording segment: {e}")
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass
            return "Failed to prepare recording segment.", 500

    return send_from_directory(SEEK_CACHE_DIR, cache_name)

@app.route('/motions/<path:filename>')
@login_required
def motions(filename):
    filename = os.path.basename(filename)
    return send_from_directory(MOTIONS_DIR, filename)

@app.route('/stats')
@login_required
def stats_page():
    return render_template('stats.html')



# API endpoint for motion configuration
@app.route('/api/motion_config', methods=['GET', 'POST'])
@login_required
def motion_config_api():
    if request.method == 'GET':
        cfg = load_motion_config()
        cfg['zone'] = normalize_motion_zone(cfg.get('zone'))
        # Mask password
        if cfg.get('smtp') and cfg['smtp'].get('password'):
            cfg['smtp']['password'] = '••••••••'
        return cfg
    else:
        # CSRF check handled by before_request
        data = request.get_json()
        if not data:
            return {'error': 'Invalid JSON'}, 400
        cfg = load_motion_config()
        # Update allowed fields
        if 'enabled' in data:
            cfg['enabled'] = bool(data['enabled'])
        if 'sensitivity' in data:
            cfg['sensitivity'] = max(1, min(100, int(data['sensitivity'])))
        if 'zone' in data:
            cfg['zone'] = normalize_motion_zone(data['zone'])
        if 'smtp' in data:
            smtp_data = data['smtp'].copy()
            if smtp_data.get('password') == '••••••••':
                smtp_data.pop('password')
            cfg['smtp'].update(smtp_data)
        save_motion_config(cfg)
        global motion_config, prev_crop
        motion_config = cfg
        prev_crop = None
        return {'status': 'saved'}



@app.route('/api/stats')
@login_required
def api_stats():
    recordings = sorted([
        f for f in os.listdir(RECORDINGS_DIR)
        if f.endswith('.mov') or f.endswith('.mp4')
    ], reverse=True)
    timelapse_frame_count = len([
        f for f in os.listdir(TIMELAPSE_FRAMES_DIR)
        if f.endswith(".jpg")
    ])
    motion_events = list_motion_events()
    used_bytes = get_total_storage_size()
    used_gb = used_bytes / (1024**3)
    
    return {
        "recording_count": len(recordings),
        "timelapse_frame_count": timelapse_frame_count,
        "motion_event_count": len([
            f for f in os.listdir(MOTIONS_DIR)
            if f.lower().endswith(('.jpg', '.jpeg'))
        ]),
        "motion_events": motion_events,
        "storage_used_gb": round(used_gb, 4),
        "storage_max_gb": MAX_STORAGE_GB,
        "storage_percent": min(round((used_gb / MAX_STORAGE_GB) * 100, 1), 100.0),
        "recordings": recordings,
        "audio_enabled": AUDIO_ENABLED,
        "recording_audio_available": recording_audio_available,
        "audio_device": AUDIO_DEVICE,
        "audio_input_format": AUDIO_INPUT_FORMAT
    }



# Check for FFmpeg availability at startup
ffmpeg_path = shutil.which('ffmpeg')
if not ffmpeg_path:
    app.logger.warning('FFmpeg not found in PATH. Timelapse generation will be unavailable.')

# Helper to generate timelapse video using FFmpeg
def generate_timelapse_video():
    output_file = os.path.join(TIMELAPSE_DIR, 'generated_timelapse.mp4')
    if not ffmpeg_path:
        app.logger.error('Cannot generate timelapse because FFmpeg is unavailable.')
        return None
    # Build ffmpeg command
    cmd = [ffmpeg_path, '-y', '-framerate', '30', '-pattern_type', 'glob', '-i', f"{TIMELAPSE_FRAMES_DIR}/*.jpg",
           '-c:v', 'libx264', '-pix_fmt', 'yuv420p', output_file]
    try:
        subprocess.run(cmd, check=True)
        app.logger.info('Timelapse video generated')
        return output_file
    except Exception as e:
        app.logger.error(f'Failed to generate timelapse: {e}')
        return None

# Route to download timelapse video
@app.route('/download_timelapse')
@login_required
def download_timelapse():
    if not list_timelapse_frames():
        with frame_lock:
            frame = latest_frame.copy() if latest_frame is not None else None
        if frame is not None:
            try:
                save_timelapse_frame(frame)
            except Exception as e:
                app.logger.error(f"Failed to seed timelapse frame: {e}")

    if not list_timelapse_frames():
        return "No timelapse frames available yet. Please try again after the camera has warmed up.", 404

    video_path = generate_timelapse_video()
    if not video_path or not os.path.exists(video_path):
        return "Failed to generate timelapse.", 500
    return send_from_directory(TIMELAPSE_DIR, os.path.basename(video_path), as_attachment=True)


# =========================================
# START SERVER
# =========================================

if __name__ == '__main__':
    # Start background storage cleanup thread
    threading.Thread(target=cleanup_storage, daemon=True).start()
    host = os.getenv('FLASK_HOST', '0.0.0.0')
    port = int(os.getenv('FLASK_PORT', 5000))
    app.run(host=host, port=port, threaded=True)
