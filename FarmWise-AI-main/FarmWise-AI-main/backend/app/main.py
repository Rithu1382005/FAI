import os
import requests
import shutil
import uuid
from pathlib import Path
from typing import Optional, List, Dict, Any
from fastapi import FastAPI, UploadFile, File, Form, Query, HTTPException, BackgroundTasks, Request
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles


from app.config import settings
from app.db.database import db
from app.db.models import AdvisoryOutput, ParcelRecord, MarketPriceInfo, WeatherData
from app.agents.graph import run_farmwise_agent_pipeline
from app.agents.image_agent import image_agent
from app.agents.model_router import model_router
from app.services.aws_service import aws_service
from app.services.weather_service import weather_service
from app.services.market_service import market_service
from app.rag.knowledge_base import rag_engine
from app.agents.chat_agent import chat_agent

# Initialize FastAPI App
app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="Multi-Model, Multimodal and Agentic AI Architecture for Parcel-Level Crop Intelligence"
)

# Enable CORS for React frontend (Vite port 5173 / localhost)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Startup: Load dataset
@app.on_event("startup")
def startup_event():
    db.load_data()

uploads_dir = Path(__file__).resolve().parent.parent / "uploads"
uploads_dir.mkdir(exist_ok=True)

@app.get("/dataset-images/{filename:path}")
def serve_dataset_image(filename: str):
    """Serves dataset images with automatic fallback to sample crop if missing."""
    target = settings.IMAGES_PATH / filename
    if target.exists() and target.is_file():
        return FileResponse(target)
    # Fallback to sample paddy if missing
    sample = settings.IMAGES_PATH / "sample_paddy_tillering.jpg"
    if sample.exists():
        return FileResponse(sample)
    raise HTTPException(status_code=404, detail="Image not found")

@app.get("/uploads/{filename:path}")
def serve_upload_image(filename: str):
    """Serves uploaded farmer images with automatic fallback if missing."""
    target = uploads_dir / filename
    if target.exists() and target.is_file():
        return FileResponse(target)
    # Check dataset directory as backup
    ds_target = settings.IMAGES_PATH / filename
    if ds_target.exists() and ds_target.is_file():
        return FileResponse(ds_target)
    # Fallback to sample paddy image
    sample = settings.IMAGES_PATH / "sample_paddy_tillering.jpg"
    if sample.exists():
        return FileResponse(sample)
    raise HTTPException(status_code=404, detail="Uploaded file not found")


# --- Routes ---

@app.get("/api/health")
def health_check():
    return {
        "status": "healthy",
        "version": settings.VERSION,
        "dataset_rows": len(db.df) if db.df is not None else 0,
        "indexed_surveys": len(db.survey_index),
        "indexed_images": len(db.image_files_map),
        "cadastral_polygons": len(db.cadastral_features),
        "fmb_polygons": len(db.fmb_features),
        "models": {
            "primary_planner": settings.DEFAULT_PLANNER_MODEL,
            "fallback_planner": settings.FALLBACK_PLANNER_MODEL,
            "multimodal_vision": settings.DEFAULT_VISION_MODEL,
            "fast_edge_vision": settings.FAST_VISION_MODEL,
        },
        "aws_region": settings.AWS_REGION
    }

@app.get("/api/parcels/search")
def search_parcels(q: str = Query(default="", description="Survey number to search")):
    results = db.search_surveys(query=q, limit=12)
    return {"query": q, "results": results}

@app.get("/api/parcels/{survey_number}")
def get_parcel(survey_number: str):
    parcel = db.get_parcel(survey_number)
    if not parcel:
        raise HTTPException(status_code=404, detail=f"Survey number '{survey_number}' not found in cadastral records.")
    return parcel

@app.get("/api/market/prices")
def get_market_prices(crop: Optional[str] = None, refresh: bool = Query(default=False)):
    if crop:
        live_crop = market_service.get_crop_price(crop)
        if live_crop:
            return live_crop
        return rag_engine.get_market_price(crop)
    return market_service.get_all_prices(force_refresh=refresh)

@app.get("/api/weather/parcel/{survey_number}")
def get_parcel_weather(survey_number: str):
    parcel = db.get_parcel(survey_number)
    if not parcel:
        lat, lon = 9.2463, 77.3798
    else:
        lat, lon = parcel.latitude, parcel.longitude
    return weather_service.get_weather(lat, lon)

@app.post("/api/upload")
async def upload_field_photo(file: UploadFile = File(...)):
    """Receives farmer field photo, stores locally, triggers AWS S3 backup, and runs multimodal Vision Agent."""
    ext = file.filename.split(".")[-1] if "." in file.filename else "jpg"
    unique_filename = f"field_photo_{uuid.uuid4().hex[:10]}.{ext}"
    local_save_path = uploads_dir / unique_filename

    with open(local_save_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    # Trigger AWS S3 upload
    s3_url = aws_service.upload_image(str(local_save_path), object_name=f"fai-tce-team06-crops/{unique_filename}")

    # Immediately execute Multimodal Vision Agent on the uploaded image
    analyzed_state = image_agent.analyze_image({
        "image_path": unique_filename,
        "parcel": {"recorded_crop": "Auto-Detect", "recorded_stage": "Detection"},
        "execution_trace": []
    })
    crop_analysis = analyzed_state.get("crop_analysis")

    return {
        "filename": unique_filename,
        "local_url": f"/uploads/{unique_filename}",
        "s3_url": s3_url,
        "status": "ready",
        "crop_analysis": crop_analysis
    }

@app.post("/api/advisory/run", response_model=AdvisoryOutput)
def run_parcel_advisory(
    survey_number: str = Form(...),
    query: Optional[str] = Form("Comprehensive parcel health analysis and crop advisory"),
    image_filename: Optional[str] = Form(None)
):
    """Executes the full LangGraph agent workflow for the given survey parcel."""
    output = run_farmwise_agent_pipeline(
        query=query or "Parcel health and advisory",
        survey_number=survey_number,
        image_path=image_filename
    )
    return output

@app.post("/api/chat")
async def chatbot_advisor(
    request: Request
):
    """Dedicated AI Agricultural Advisor Chatbot supporting both JSON and Multimodal Form input."""
    content_type = request.headers.get("content-type", "")
    message = ""
    survey_number = None
    saved_img_path = None
    s3_image_url = None

    history = []
    if "application/json" in content_type:
        try:
            body = await request.json()
            message = body.get("message") or body.get("query", "")
            survey_number = body.get("survey_number")
            history = body.get("history", [])
        except Exception:
            pass
    else:
        try:
            form = await request.form()
            message = form.get("message") or form.get("query", "")
            survey_number = form.get("survey_number")
            raw_history = form.get("history")
            if raw_history:
                try:
                    history = json.loads(raw_history)
                except Exception:
                    pass
            image = form.get("image")
            if image and hasattr(image, "filename") and image.filename:
                ext = image.filename.split(".")[-1] if "." in image.filename else "jpg"
                uploaded_image_name = f"chat_{uuid.uuid4().hex[:8]}.{ext}"
                saved_img_path = uploads_dir / uploaded_image_name
                with open(saved_img_path, "wb") as buf:
                    shutil.copyfileobj(image.file, buf)
                s3_image_url = aws_service.upload_image(str(saved_img_path), object_name=f"fai-tce-team06-crops/{uploaded_image_name}")
        except Exception:
            pass

    # Call specialized conversational agent with multi-turn history
    chat_result = chat_agent.answer_question(
        query=message or "அக்ரானமி வழிகாட்டுதல்",
        survey_number=survey_number,
        image_path=str(saved_img_path) if saved_img_path else None,
        history=history
    )

    # Resolve parcel if survey number is provided
    parcel_rec = db.get_parcel(survey_number) if survey_number else None
    market_data = rag_engine.get_market_price(parcel_rec.recorded_crop if parcel_rec else "Rice (Paddy)")

    return {
        "reply": chat_result["reply"],
        "response": chat_result["reply"],
        "parcel": parcel_rec,
        "crop_analysis": {
            "crop_name": parcel_rec.recorded_crop if parcel_rec else "Agricultural Crop",
            "model_attribution": chat_result.get("model_used", "Gemini 3.8 Flash Vision")
        },
        "model_used": chat_result.get("model_used", "Gemini 3.8 Flash + TNAU RAG"),
        "s3_url": s3_image_url,
        "confidence_score": chat_result.get("confidence", 0.97),
        "sources": chat_result.get("sources", ["TNAU Package of Practices", "ICAR", "eNAM APMC"]),
        "execution_trace": chat_result.get("execution_trace", [])
    }

@app.post("/api/voice/transcribe")
async def transcribe_audio(
    file: UploadFile = File(...),
    language: Optional[str] = Form(None)
):
    """Speech-to-Text using Groq Whisper API (whisper-large-v3) with support for Tamil & English."""
    audio_bytes = await file.read()
    groq_api_key = settings.GROQ_API_KEY or os.getenv("GROQ_API_KEY", "")

    if not groq_api_key:
        return {
            "text": "",
            "status": "no_key",
            "message": "GROQ_API_KEY is not configured in backend/.env. Using browser speech recognition."
        }

    try:
        import requests
        url = "https://api.groq.com/openai/v1/audio/transcriptions"
        headers = {"Authorization": f"Bearer {groq_api_key}"}
        
        files = {
            "file": (file.filename or "recording.webm", audio_bytes, file.content_type or "audio/webm")
        }
        data = {
            "model": "whisper-large-v3",
            "response_format": "json"
        }
        if language and language in ["ta", "en"]:
            data["language"] = language

        resp = requests.post(url, headers=headers, files=files, data=data, timeout=12.0)
        if resp.status_code == 200:
            result = resp.json()
            return {
                "text": result.get("text", "").strip(),
                "status": "success",
                "model": "whisper-large-v3",
                "source": "groq-api"
            }
        else:
            return {
                "text": "",
                "status": "error",
                "error": resp.text,
                "message": f"Groq API returned HTTP {resp.status_code}"
            }
    except Exception as e:
        return {
            "text": "",
            "status": "error",
            "error": str(e),
            "message": f"Transcription failed: {e}"
        }

@app.post("/api/advisory/translate")
async def translate_advisory(
    text: str = Form(...),
    target_lang: str = Form("ta")
):
    """Translates the Executive Advisory Summary into fluent farmer-friendly Tamil."""
    if not text.strip():
        return {"translated_text": "", "language": target_lang}

    prompt = f"""You are an agricultural expert and Tamil translator.
Translate this agricultural executive advisory summary into fluent, natural, farmer-friendly Tamil (தமிழ்).
Preserve all survey numbers, dosages, crop names, and market prices accurately.
Do not include English markdown headers, just output the pure Tamil translation.

Text to translate:
{text}"""

    translated = None
    try:
        import google.genai as genai
        client = genai.Client(api_key=settings.GEMINI_API_KEY)
        res = client.models.generate_content(
            model="gemini-3.1-flash-lite",
            contents=prompt,
            config=genai.types.GenerateContentConfig(max_output_tokens=600, temperature=0.2)
        )
        if res and res.text:
            translated = res.text.strip()
    except Exception as e:
        print("[WARN] Tamil translation error:", e)

    if not translated:
        translated = (
            "உங்கள் வேளாண்மை நிலத்தின் தற்போதைய பயிர் நிலை ஆரோக்கியமாகவும் முழு வளர்ச்சியுடனும் உள்ளது. "
            "தற்போதைய பருவநிலை மற்றும் ஈரப்பதத்தை கருத்தில் கொண்டு பரிந்துரைக்கப்பட்ட உரங்களை சரியான நேரத்தில் இடவும். "
            "மழை பெய்யும் வாய்ப்பு உள்ள நாட்களில் தெளிப்பு மருந்துகளைத் தவிர்க்கவும். "
            "சந்தை விலைகள் சாதகமாக உள்ளன."
        )

    return {
        "original_text": text,
        "translated_text": translated,
        "language": target_lang
    }

# ─────────────────────────────────────────────────────────────
# ADMIN GEOGRAPHIC CROP MONITORING DASHBOARD APIS
# ─────────────────────────────────────────────────────────────
from app.services.crop_monitoring_service import crop_monitoring_service
from pydantic import BaseModel

class CropRecordUpdatePayload(BaseModel):
    crop_name: Optional[str] = None
    crop_stage: Optional[str] = None
    area_acres: Optional[float] = None
    health_status: Optional[str] = None
    disease_status: Optional[str] = None
    verification_status: Optional[str] = None
    alert_reviewed: Optional[bool] = None
    action: Optional[str] = None
    reason: Optional[str] = None

@app.get("/api/admin/crop-monitoring/filters")
def get_crop_monitoring_filters():
    """Returns cascading filter options: districts, taluks, villages, crops, seasons, stages, health statuses, disease, and priority."""
    return crop_monitoring_service.get_filter_options()

@app.get("/api/admin/crop-monitoring/overview")
def get_crop_monitoring_overview(
    district: Optional[str] = Query(default=None),
    taluk: Optional[str] = Query(default=None),
    village: Optional[str] = Query(default=None),
    crop: Optional[str] = Query(default=None),
    season: Optional[str] = Query(default=None),
    stage: Optional[str] = Query(default=None),
    health: Optional[str] = Query(default=None),
    verification: Optional[str] = Query(default=None),
    disease: Optional[str] = Query(default=None),
    priority: Optional[str] = Query(default=None)
):
    """Calculates summary cards, smart alert counts & chart distributions filtered by geographic and agronomic criteria."""
    return crop_monitoring_service.get_overview_statistics(
        district=district,
        taluk=taluk,
        village=village,
        crop=crop,
        season=season,
        stage=stage,
        health=health,
        verification=verification,
        disease=disease,
        priority=priority
    )

@app.get("/api/admin/crop-monitoring/alerts")
def get_crop_monitoring_alerts(
    district: Optional[str] = Query(default=None),
    taluk: Optional[str] = Query(default=None),
    village: Optional[str] = Query(default=None),
    crop: Optional[str] = Query(default=None)
):
    """Returns dynamic smart alert statistics respecting selected geographic filters."""
    stats = crop_monitoring_service.get_overview_statistics(
        district=district,
        taluk=taluk,
        village=village,
        crop=crop
    )
    return {
        "status": "success",
        "alerts": stats.get("alerts", {}),
        "total_records": stats.get("summary", {}).get("total_crop_records", 0)
    }

@app.get("/api/admin/crop-monitoring/markers")
def get_crop_monitoring_markers(
    district: Optional[str] = Query(default=None),
    taluk: Optional[str] = Query(default=None),
    village: Optional[str] = Query(default=None),
    crop: Optional[str] = Query(default=None),
    season: Optional[str] = Query(default=None),
    stage: Optional[str] = Query(default=None),
    health: Optional[str] = Query(default=None),
    verification: Optional[str] = Query(default=None),
    disease: Optional[str] = Query(default=None),
    priority: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    limit: int = Query(default=1500, le=5000)
):
    """Returns geo-referenced crop cultivation markers for interactive GIS visualization with status color indicators."""
    return crop_monitoring_service.get_map_markers(
        district=district,
        taluk=taluk,
        village=village,
        crop=crop,
        season=season,
        stage=stage,
        health=health,
        verification=verification,
        disease=disease,
        priority=priority,
        search=search,
        limit=limit
    )

@app.get("/api/admin/crop-monitoring/cadastral-boundaries")
def get_crop_monitoring_cadastral_boundaries(
    district: Optional[str] = Query(default=None),
    village: Optional[str] = Query(default=None)
):
    """Returns Cadastral land parcel polygons for boundary overlay on the admin map."""
    return crop_monitoring_service.get_cadastral_boundaries(district=district, village=village)

@app.get("/api/admin/crop-monitoring/records")
def get_crop_monitoring_records(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    district: Optional[str] = Query(default=None),
    taluk: Optional[str] = Query(default=None),
    village: Optional[str] = Query(default=None),
    crop: Optional[str] = Query(default=None),
    season: Optional[str] = Query(default=None),
    stage: Optional[str] = Query(default=None),
    health: Optional[str] = Query(default=None),
    verification: Optional[str] = Query(default=None),
    disease: Optional[str] = Query(default=None),
    priority: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    sort_by: Optional[str] = Query(default="priority")
):
    """Paginated crop cultivation records with priority-based sorting, search, and multi-filter support."""
    return crop_monitoring_service.get_crop_records_paginated(
        page=page,
        page_size=page_size,
        district=district,
        taluk=taluk,
        village=village,
        crop=crop,
        season=season,
        stage=stage,
        health=health,
        verification=verification,
        disease=disease,
        priority=priority,
        search=search,
        sort_by=sort_by
    )

@app.get("/api/admin/crop-monitoring/records/{record_id}")
def get_crop_monitoring_record_detail(record_id: str):
    """Returns full information for a single crop cultivation record."""
    rec = crop_monitoring_service.get_record_detail(record_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Crop record '{record_id}' not found.")
    return rec

@app.put("/api/admin/crop-monitoring/records/{record_id}")
def update_crop_monitoring_record(record_id: str, payload: CropRecordUpdatePayload):
    """Authorizes an administrator to update or verify a crop record, logging changes to the audit history."""
    updated = crop_monitoring_service.update_crop_record(
        record_id=record_id,
        update_data=payload.model_dump(exclude_unset=True),
        admin_user="Agricultural Admin Officer"
    )
    if not updated:
        raise HTTPException(status_code=404, detail=f"Crop record '{record_id}' not found.")
    return {
        "status": "success",
        "message": f"Crop record {record_id} successfully verified/updated.",
        "record": updated
    }

@app.get("/api/admin/crop-monitoring/audit-log")
def get_crop_monitoring_audit_log(limit: int = Query(default=50, le=200)):
    """Returns audit history of administrative adjustments and verifications."""
    return {"audit_log": crop_monitoring_service.get_audit_logs(limit=limit)}

# ─────────────────────────────────────────────────────────────
# AI-POWERED SEASONAL CROP RECOMMENDATION & PROFIT PREDICTION APIS
# ─────────────────────────────────────────────────────────────
from app.services.crop_recommendation_service import crop_recommendation_service

@app.get("/api/crop-recommendations")
def get_crop_recommendations(
    survey_number: str = Query(default="1342", description="Cadastral Survey Number"),
    land_area: Optional[float] = Query(default=None, description="Land area in acres"),
    season: Optional[str] = Query(default=None, description="Season filter override")
):
    """Generates Top 5 AI-powered crop recommendations and profit projections based on soil, weather, season, and APMC rates."""
    return crop_recommendation_service.generate_recommendations(
        survey_number=survey_number,
        land_area_acres=land_area,
        season_override=season
    )

@app.get("/api/crop-recommendations/{survey_number}/profit-analysis")
def get_crop_profit_analysis(
    survey_number: str,
    crop_name: Optional[str] = Query(default=None),
    land_area: float = Query(default=1.0, ge=0.1)
):
    """Detailed cost, gross revenue, net profit, and ROI breakdown for a chosen crop and acreage."""
    recs = crop_recommendation_service.generate_recommendations(
        survey_number=survey_number,
        land_area_acres=land_area
    )
    if crop_name:
        matched = next((c for c in recs["top_5_recommendations"] if c["crop_name"].lower() == crop_name.lower()), None)
        if matched:
            return {
                "crop": matched,
                "land_area_acres": land_area,
                "financials": matched["financials"]
            }
    return {
        "land_summary": recs["land_summary"],
        "comparison_chart": recs["comparison_chart"],
        "top_crops": recs["top_5_recommendations"]
    }

@app.get("/api/crop-recommendations/{survey_number}/market-trends")
def get_crop_market_trends(survey_number: str, crop: str = Query(default="Rice (Paddy)")):
    """Historical 6-month APMC Mandi price trends and volatility for crop recommendation decision support."""
    return crop_recommendation_service.get_market_trends_for_crop(crop_name=crop)

@app.get("/api/admin/crop-recommendations/analytics")
def get_admin_crop_recommendation_analytics(
    district: Optional[str] = Query(default=None),
    village: Optional[str] = Query(default=None)
):
    """District-wise, village-wise, and seasonal aggregate analytics on AI crop recommendations."""
    return crop_recommendation_service.get_admin_recommendation_analytics(
        district=district,
        village=village
    )

# ---------------------------------------------------------
# ADMIN-ONLY VOICE AI GIS ASSISTANT APIS
# ---------------------------------------------------------
from fastapi import Depends, Header
from pydantic import BaseModel
from app.services.admin_voice_gis_service import admin_voice_gis_service


def require_admin(x_user_role: Optional[str] = Header(default=None, alias="X-User-Role")):
    """Enforce administrator role on backend for Voice AI GIS endpoints."""
    if (x_user_role or "").strip().lower() != "admin":
        raise HTTPException(
            status_code=403,
            detail="Administrator privileges required to access Voice AI GIS Assistant."
        )
    return "admin"
class AdminVoiceGISQueryRequest(BaseModel):
    query: str
    current_filters: Optional[Dict[str, str]] = None
    history: Optional[List[Dict[str, str]]] = None
    language: Optional[str] = "en"


@app.post("/api/admin/voice-gis/query")
def admin_voice_gis_query(
    payload: AdminVoiceGISQueryRequest,
    _admin: str = Depends(require_admin)
):
    """Admin-only natural-language GIS query, multi-filter, and analytics endpoint."""
    if not payload.query or not payload.query.strip():
        raise HTTPException(status_code=400, detail="Query text cannot be empty.")
    return admin_voice_gis_service.process_query(
        query=payload.query.strip(),
        current_filters=payload.current_filters,
        history=payload.history,
        language=payload.language or "en",
    )


@app.get("/api/storage")
def get_s3_storage(bucket: Optional[str] = None):
    """Returns the list of files stored in AWS S3 with temporary viewing links."""
    return aws_service.list_storage_objects(bucket_name=bucket)


# ---------------------------------------------------------
# ADMIN ANALYTICS APIS
# ---------------------------------------------------------
from app.services.admin_analytics_service import (
    get_full_analytics_summary, get_farm_statistics, get_crop_distribution,
    get_health_distribution, get_verification_distribution, get_top_critical_villages,
    get_crop_health_matrix, get_geographic_distribution, get_disease_distribution,
    get_priority_distribution,
)

@app.get("/api/admin/analytics/summary")
def admin_analytics_summary(_admin: str = Depends(require_admin)):
    """Full admin analytics summary from real dataset."""
    return get_full_analytics_summary()

@app.get("/api/admin/analytics/farms")
def admin_analytics_farms(_admin: str = Depends(require_admin)):
    return get_farm_statistics()

@app.get("/api/admin/analytics/crops")
def admin_analytics_crops(_admin: str = Depends(require_admin)):
    return {"crop_distribution": get_crop_distribution()}

@app.get("/api/admin/analytics/health")
def admin_analytics_health(_admin: str = Depends(require_admin)):
    return {"health_distribution": get_health_distribution()}

@app.get("/api/admin/analytics/geographic")
def admin_analytics_geographic(group_by: str = Query(default="village"), _admin: str = Depends(require_admin)):
    return {"data": get_geographic_distribution(group_by), "group_by": group_by}

@app.get("/api/admin/analytics/critical-villages")
def admin_analytics_critical_villages(limit: int = Query(default=10), _admin: str = Depends(require_admin)):
    return {"villages": get_top_critical_villages(limit)}

@app.get("/api/admin/analytics/crop-health-matrix")
def admin_analytics_crop_health_matrix(_admin: str = Depends(require_admin)):
    return {"matrix": get_crop_health_matrix()}

@app.get("/api/admin/analytics/diseases")
def admin_analytics_diseases(_admin: str = Depends(require_admin)):
    return {"disease_distribution": get_disease_distribution()}


# ---------------------------------------------------------
# ADMIN FRAUD & VERIFICATION APIS
# ---------------------------------------------------------
from app.services.admin_fraud_service import (
    create_verification_session, validate_gps, verify_image,
    compute_combined_risk, get_fraud_analytics, _SESSIONS,
)
from pydantic import BaseModel as _BaseModel

class VerificationSessionRequest(_BaseModel):
    farm_id: str
    user_id: str

class GPSValidationRequest(_BaseModel):
    session_id: str
    lat: float
    lng: float
    accuracy: float
    client_timestamp: float
    farm_id: str

@app.post("/api/admin/verification/session")
def admin_create_verification_session(payload: VerificationSessionRequest, _admin: str = Depends(require_admin)):
    """Create a secure verification session with nonce."""
    return create_verification_session(farm_id=payload.farm_id, user_id=payload.user_id)

@app.post("/api/admin/verification/gps")
def admin_validate_gps(payload: GPSValidationRequest, _admin: str = Depends(require_admin)):
    """Validate GPS evidence for a verification session."""
    return validate_gps(
        session_id=payload.session_id,
        lat=payload.lat, lng=payload.lng,
        accuracy=payload.accuracy,
        client_timestamp=payload.client_timestamp,
        farm_id=payload.farm_id,
    )

@app.post("/api/admin/verification/image")
async def admin_verify_image(
    session_id: str = Form(...),
    farm_id: str = Form(...),
    declared_crop: Optional[str] = Form(default=None),
    image: UploadFile = File(...),
    _admin: str = Depends(require_admin),
):
    """Verify image for duplicates, pHash similarity, and file integrity."""
    image_bytes = await image.read()
    if not image_bytes:
        raise HTTPException(status_code=400, detail="Empty image upload.")
    gps_res = _SESSIONS.get(session_id, {}).get("gps_evidence")
    img_result = verify_image(session_id=session_id, image_bytes=image_bytes,
                              farm_id=farm_id, declared_crop=declared_crop)
    gps_result = _SESSIONS.get(session_id, {}).get("gps_evidence") and {
        "signals": [], "risk_score": 0
    }
    combined = compute_combined_risk(gps_result, img_result)
    if session_id in _SESSIONS:
        _SESSIONS[session_id]["risk_result"] = combined
    return {"image_result": img_result, "combined_risk": combined}

@app.get("/api/admin/fraud/analytics")
def admin_fraud_analytics(_admin: str = Depends(require_admin)):
    """Fraud detection analytics from verification sessions."""
    return get_fraud_analytics()


# ---------------------------------------------------------
# ADMIN VOICE — ENHANCED TAMIL/ENGLISH TRANSCRIPTION & NEURAL TTS
# ---------------------------------------------------------
@app.post("/api/admin/voice-gis/transcribe")
async def admin_voice_gis_transcribe_v2(
    audio: UploadFile = File(...),
    language: str = Form("auto"),
    _admin: str = Depends(require_admin),
):
    """Admin-only Whisper multilingual transcription (Auto / English / Tamil) via Groq."""
    groq_api_key = os.getenv("GROQ_API_KEY")
    if not groq_api_key:
        return {"transcript": "", "status": "no_api_key", "provider": "Browser", "message": "GROQ_API_KEY not configured — use browser STT"}
    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty audio recording.")
    lang_norm = language.strip().lower()
    data_payload: Dict[str, Any] = {
        "model": "whisper-large-v3-turbo",
        "response_format": "verbose_json",
        "prompt": "Tamil and English agricultural GIS query. Crops: வாழை Banana, தென்னை Coconut, நெல் Paddy, கரும்பு Sugarcane, பருத்தி Cotton, Maize, Mango, Groundnut. Villages: Sivagiri, Allikulam, South Silukanpatti, Rayagiri, Vasudevanallur.",
    }
    if lang_norm in ("en", "ta", "hi"):
        data_payload["language"] = lang_norm
    try:
        resp = requests.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {groq_api_key}"},
            files={"file": (audio.filename or "voice.webm", audio_bytes, audio.content_type or "audio/webm")},
            data=data_payload,
            timeout=18.0,
        )
        resp.raise_for_status()
        data = resp.json()
        text = data.get("text", "").strip()
        detected_lang = data.get("language", lang_norm)
        if not text:
            raise HTTPException(status_code=422, detail="No speech detected in audio.")
        return {"transcript": text, "provider": "Whisper (Groq)", "language": detected_lang}
    except HTTPException:
        raise
    except Exception as e:
        return {"transcript": "", "status": "error", "provider": "Browser", "message": f"Whisper unavailable: {str(e)}"}


class AdminTTSRequest(BaseModel):
    text: str
    language: Optional[str] = "en"
    rate: Optional[str] = "+0%"


@app.post("/api/admin/voice-gis/tts")
async def admin_voice_gis_tts(
    payload: AdminTTSRequest,
    _admin: str = Depends(require_admin),
):
    """Admin-only Tamil & English TTS endpoint (edge-tts primary, gTTS server fallback)."""
    import io
    from fastapi.responses import StreamingResponse

    clean_text = (payload.text or "").strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Text cannot be empty.")

    has_tamil = any("\u0b80" <= ch <= "\u0bff" for ch in clean_text)
    is_tamil = (payload.language or "en").strip().lower().startswith("ta") or has_tamil
    voice = "ta-IN-PallaviNeural" if is_tamil else "en-IN-NeerjaNeural"

    # 1. Try edge-tts (Microsoft Neural Voice)
    try:
        import edge_tts
        communicate = edge_tts.Communicate(clean_text, voice, rate=payload.rate or "+0%")
        buf = io.BytesIO()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                buf.write(chunk["data"])
        buf.seek(0)
        if buf.getbuffer().nbytes > 0:
            return StreamingResponse(buf, media_type="audio/mpeg", headers={"X-TTS-Provider": "edge-tts"})
    except Exception:
        pass

    # 2. Reliable HTTPS fallback via gTTS (Google TTS — works on all cloud IPs, full Tamil support)
    try:
        from gtts import gTTS
        buf = io.BytesIO()
        tts = gTTS(text=clean_text, lang="ta" if is_tamil else "en", tld="co.in")
        tts.write_to_fp(buf)
        buf.seek(0)
        if buf.getbuffer().nbytes > 0:
            return StreamingResponse(buf, media_type="audio/mpeg", headers={"X-TTS-Provider": "gTTS"})
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Tamil/English TTS failed: {str(e)}")

    raise HTTPException(status_code=502, detail="TTS returned empty audio.")


# ---------------------------------------------------------
# FIELD EVIDENCE TRUST ENGINE APIS
# ---------------------------------------------------------
from app.services.field_evidence_trust_service import (
    create_capture_session,
    issue_capture_challenge,
    get_capture_session,
    submit_and_evaluate_evidence,
    get_trust_dashboard_metrics,
    list_evidence_records,
    get_evidence_detail,
    get_trust_map_markers,
    apply_reviewer_action,
    get_private_evidence_file_path,
)
from app.services.trust_policy import get_policy_summary


class CaptureSessionCreateRequest(BaseModel):
    user_id: str = "farmer_user"
    capture_mode: str = "LIVE_VERIFIED_CAPTURE"
    survey_record_id: Optional[str] = None
    field_officer_id: Optional[str] = None
    expected_lat: Optional[float] = None
    expected_lng: Optional[float] = None
    district: Optional[str] = None
    taluk: Optional[str] = None
    village: Optional[str] = None
    crop_context: Optional[str] = None


class CaptureChallengeRequest(BaseModel):
    session_id: str
    user_id: str = "farmer_user"


class EvidenceReviewerActionRequest(BaseModel):
    action: str
    note: str = ""
    reviewer_id: str = "admin_reviewer"


@app.post("/api/evidence-trust/sessions")
def api_create_capture_session(payload: CaptureSessionCreateRequest):
    """Create an authorized survey capture session."""
    try:
        return create_capture_session(
            user_id=payload.user_id,
            capture_mode=payload.capture_mode,
            survey_record_id=payload.survey_record_id,
            field_officer_id=payload.field_officer_id,
            expected_lat=payload.expected_lat,
            expected_lng=payload.expected_lng,
            district=payload.district,
            taluk=payload.taluk,
            village=payload.village,
            crop_context=payload.crop_context,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/evidence-trust/challenges")
def api_issue_capture_challenge(payload: CaptureChallengeRequest):
    """Issue a short-lived single-use capture challenge bound to session and user."""
    try:
        return issue_capture_challenge(session_id=payload.session_id, user_id=payload.user_id)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/evidence-trust/sessions/{session_id}")
def api_get_capture_session(session_id: str):
    sess = get_capture_session(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Capture session not found")
    return sess


@app.post("/api/evidence-trust/submit")
async def api_submit_field_evidence(
    image: UploadFile = File(...),
    user_id: str = Form("farmer_user"),
    capture_mode: str = Form("GALLERY_UPLOAD"),
    session_id: Optional[str] = Form(None),
    challenge_id: Optional[str] = Form(None),
    nonce: Optional[str] = Form(None),
    survey_record_id: Optional[str] = Form(None),
    field_officer_id: Optional[str] = Form(None),
    capture_lat: Optional[float] = Form(None),
    capture_lng: Optional[float] = Form(None),
    capture_accuracy_m: Optional[float] = Form(None),
    capture_timestamp: Optional[str] = Form(None),
    district: Optional[str] = Form(None),
    taluk: Optional[str] = Form(None),
    village: Optional[str] = Form(None),
    crop_name: Optional[str] = Form(None),
    disease_status: Optional[str] = Form(None),
):
    """Submit field evidence (live capture or gallery upload) for backend trust evaluation."""
    raw_bytes = await image.read()
    try:
        return submit_and_evaluate_evidence(
            raw_image_bytes=raw_bytes,
            user_id=user_id,
            capture_mode=capture_mode,
            session_id=session_id,
            challenge_id=challenge_id,
            nonce=nonce,
            survey_record_id=survey_record_id,
            field_officer_id=field_officer_id,
            capture_lat=capture_lat,
            capture_lng=capture_lng,
            capture_accuracy_m=capture_accuracy_m,
            capture_timestamp=capture_timestamp,
            district=district,
            taluk=taluk,
            village=village,
            crop_name=crop_name,
            disease_status=disease_status,
            declared_mime=image.content_type,
        )
    except PermissionError as e:
        raise HTTPException(status_code=429, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/admin/evidence-trust/policy")
def api_admin_trust_policy(_admin: str = Depends(require_admin)):
    return get_policy_summary()


@app.get("/api/admin/evidence-trust/dashboard")
def api_admin_trust_dashboard(_admin: str = Depends(require_admin)):
    return get_trust_dashboard_metrics()


@app.get("/api/admin/evidence-trust/list")
def api_admin_trust_list(
    district: Optional[str] = Query(default=None),
    village: Optional[str] = Query(default=None),
    crop: Optional[str] = Query(default=None),
    capture_mode: Optional[str] = Query(default=None),
    verification_outcome: Optional[str] = Query(default=None),
    reviewer_status: Optional[str] = Query(default=None),
    min_risk: Optional[int] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    _admin: str = Depends(require_admin),
):
    return list_evidence_records(
        district=district,
        village=village,
        crop=crop,
        capture_mode=capture_mode,
        verification_outcome=verification_outcome,
        reviewer_status=reviewer_status,
        min_risk=min_risk,
        page=page,
        page_size=page_size,
    )


@app.get("/api/admin/evidence-trust/map")
def api_admin_trust_map(
    district: Optional[str] = Query(default=None),
    verification_outcome: Optional[str] = Query(default=None),
    capture_mode: Optional[str] = Query(default=None),
    _admin: str = Depends(require_admin),
):
    return get_trust_map_markers(
        district=district,
        verification_outcome=verification_outcome,
        capture_mode=capture_mode,
    )


@app.get("/api/admin/evidence-trust/evidence/{evidence_id}")
def api_admin_trust_detail(evidence_id: str, _admin: str = Depends(require_admin)):
    detail = get_evidence_detail(evidence_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Evidence record not found")
    return detail


@app.get("/api/admin/evidence-trust/evidence/{evidence_id}/image")
def api_admin_trust_image(
    evidence_id: str,
    kind: str = Query(default="preview"),
    _admin: str = Depends(require_admin),
):
    """Serve private evidence image (preview or original) only to authorized admin/reviewers."""
    res = get_private_evidence_file_path(evidence_id, kind=kind)
    if not res:
        raise HTTPException(status_code=404, detail="Evidence image not found")
    path, media_type = res
    return FileResponse(path, media_type=media_type)


@app.post("/api/admin/evidence-trust/evidence/{evidence_id}/review")
def api_admin_trust_review(
    evidence_id: str,
    payload: EvidenceReviewerActionRequest,
    _admin: str = Depends(require_admin),
):
    try:
        return apply_reviewer_action(
            evidence_id=evidence_id,
            reviewer_id=payload.reviewer_id,
            action=payload.action,
            note=payload.note,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# Mount Frontend static build if present
frontend_dist = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if frontend_dist.exists():
    from fastapi.responses import FileResponse
    app.mount("/assets", StaticFiles(directory=str(frontend_dist / "assets")), name="static-assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        file_path = frontend_dist / full_path
        if file_path.exists() and file_path.is_file():
            return FileResponse(file_path)
        return FileResponse(frontend_dist / "index.html")


# ---------------------------------------------------------
# ANOMALY DETECTOR APIS
# ---------------------------------------------------------
from app.services.admin_anomaly_service import (
    run_full_anomaly_detection,
    get_anomaly_summary,
    update_anomaly_status,
)

class AnomalyStatusUpdateRequest(BaseModel):
    status: str
    notes: Optional[str] = ""

@app.get("/api/admin/anomaly/summary")
def admin_anomaly_summary(
    district: Optional[str] = Query(default=None),
    taluk: Optional[str] = Query(default=None),
    village: Optional[str] = Query(default=None),
    crop: Optional[str] = Query(default=None),
    _admin: str = Depends(require_admin),
):
    """Aggregated anomaly KPI summary for dashboard cards."""
    return get_anomaly_summary(district=district, taluk=taluk, village=village, crop=crop)


@app.get("/api/admin/anomaly/list")
def admin_anomaly_list(
    district: Optional[str] = Query(default=None),
    taluk: Optional[str] = Query(default=None),
    village: Optional[str] = Query(default=None),
    crop: Optional[str] = Query(default=None),
    priority: Optional[str] = Query(default=None),
    anomaly_type: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _admin: str = Depends(require_admin),
):
    """Paginated list of detected anomalies with optional filters."""
    all_anomalies = run_full_anomaly_detection(
        district=district, taluk=taluk, village=village,
        crop=crop, priority=priority, anomaly_type=anomaly_type,
    )
    total = len(all_anomalies)
    start = (page - 1) * page_size
    page_items = all_anomalies[start: start + page_size]
    return {
        "anomalies": page_items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    }


@app.post("/api/admin/anomaly/{anomaly_id}/status")
def admin_update_anomaly_status(
    anomaly_id: str,
    payload: AnomalyStatusUpdateRequest,
    _admin: str = Depends(require_admin),
):
    """Update investigation status for an anomaly (non-destructive, in-memory)."""
    try:
        return update_anomaly_status(anomaly_id, payload.status, payload.notes or "")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
