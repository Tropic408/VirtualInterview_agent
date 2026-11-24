import tempfile
import uuid
from pathlib import Path

from fastapi import APIRouter, UploadFile, File, Request
from sqlalchemy import select

from app.core.db import SessionLocal
from app.models.interview import Project
from app.services.project_scan import safe_extract, scan
from app.services.project_summary import build_summary

router = APIRouter()

@router.post("/api/project")
async def upload_project(request: Request, file: UploadFile = File(...)):
    """上传 zip，跑完整条管线，返回 project_id + 摘要。

    幂等：同一份项目再传一次，指纹命中直接返回旧结果，不调模型。
    """
    st = request.app.state
    # 临时目录：with 退出即删，中间产物（解压出来的源码）不留在磁盘上
    with tempfile.TemporaryDirectory() as tmp:
        zip_path = Path(tmp) / "upload.zip"
        zip_path.write_bytes(await file.read())
        root = Path(tmp) / "src"
        safe_extract(zip_path, root)

        scan_result = scan(root)

        db = SessionLocal()
        try:
            cached = db.scalar(select(Project).where(Project.fingerprint == scan_result.fingerprint))
            if cached:
                return {"project_id": cached.id, "summary": cached.summary, "cached": True}

            summary, evidence = await build_summary(st.http_client, scan_result)
            proj = Project(id=str(uuid.uuid4()), name=file.filename or "project",
                           fingerprint=scan_result.fingerprint,
                           summary=summary, evidence_json=evidence)
            db.add(proj)
            db.commit()
            return {"project_id": proj.id, "summary": summary, "cached": False}
        finally:
            db.close()