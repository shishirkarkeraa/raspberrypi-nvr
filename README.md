# Home CCTV

Small Flask-based CCTV dashboard for Raspberry Pi and `picamera2`, with live view, rolling recordings, motion clips, and timelapse export.

## Customize your instance

1. Create `instance/config.json` from `instance/config.example.json`.
2. Change `app_name`, `watermark_text`, and `password`.
3. Start the app.

Runtime files such as secrets, generated passwords, motion settings, and media are stored under `instance/` by default so personal data stays out of the tracked repo.

## Config fields

- `app_name`: Display name used in the UI.
- `watermark_text`: Text burned into the live feed and saved video.
- `video_fps`: FPS label shown in the video overlay.
- `max_storage_gb`: Storage limit before old media is cleaned up.
- `password`: Plain-text login password for local setup convenience.
- `password_hash`: Optional Werkzeug password hash if you do not want to store a plain-text password.
- `data_dir`: Optional path for recordings, motions, timelapse files, and cache data.

## Environment overrides

The app also supports environment overrides:

- `CCTV_APP_NAME`
- `CCTV_WATERMARK_TEXT`
- `CCTV_VIDEO_FPS`
- `CCTV_MAX_STORAGE_GB`
- `CCTV_DATA_DIR`
- `CCTV_PASSWORD`
- `CCTV_PASSWORD_HASH`
- `FLASK_SECRET_KEY`

If no password is configured, the app generates one on first run and saves it to `instance/generated_password.txt`.
