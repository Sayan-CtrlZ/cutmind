# Cloud Deployment Guide (Vercel + Render/Railway)

CutMind deploys cleanly as a split full-stack architecture:
- **Frontend (`frontend/`)**: Next.js 15 studio deployed on **Vercel**.
- **Backend (`backend/`)**: Containerized Python 3.12 + FastAPI + FFmpeg service deployed on **Render**, **Railway**, or **Cloud Run** via `backend/Dockerfile`.

---

## 1. Deploy the Python + FFmpeg Backend (Render Blueprint)

1. Push this repository to GitHub:
   ```bash
   git add .
   git commit -m "feat: CutMind agentic multimodal video editor"
   gh repo create cutmind --public --source=. --push
   ```
2. Open [Render Dashboard](https://dashboard.render.com/) -> **New +** -> **Blueprint** and connect your `cutmind` GitHub repo (it reads `render.yaml` automatically).
3. In Render environment variables, set:
   - `GEMINI_API_KEY`: your Google AI Studio API key (optional if visitors paste their own session key in the UI Config modal, recommended for instant zero-friction demos).
   - `CUTMIND_CORS_ORIGINS`: add your Vercel production domain once created (note `https://*.vercel.app` is already allowed via `allow_origin_regex` in `backend/app/main.py`).
4. Verify `https://<your-render-service>.onrender.com/api/health` returns `"ffmpeg_available": true`.

> **Alternative (Railway / Fly.io):** Point Railway directly at `backend/Dockerfile` with `PORT=8000` and the same env vars from `.env.example`.

---

## 2. Deploy the Next.js Frontend (Vercel)

1. Import the same GitHub repository in [Vercel](https://vercel.com/new).
2. Set **Root Directory** to `frontend`.
3. Add Environment Variable:
   - `NEXT_PUBLIC_API_URL` = `https://<your-render-service>.onrender.com` (no trailing slash).
4. Deploy. Open the live Vercel URL and click **Load 3-Clip Sample** -> **1. Index Shots** -> **2. Run Director Cut**.

---

## 3. Running Locally (Windows / macOS / Linux)

**Backend:**
```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

**Frontend:**
```powershell
cd frontend
npm run dev
```

Open `http://localhost:3000`.
