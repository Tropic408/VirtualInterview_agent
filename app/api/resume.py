"""简历上传（M3 附带）：只存文本，不做评判。

v1 的范围就是「传得进来」。简历评判整条链路在二期（文档 :124），
所以这里不解析字段、不入向量库、不接画像层——画像层只看项目（已确认的约束）。
存原文是为了二期做评判时不用让用户重传。
"""
import logging
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_session
from app.models.interview import Resume
from app.services.parser import parse

router = APIRouter(prefix="/api", tags=["resume"])

logger = logging.getLogger(__name__)

# 简历 PDF 一般 1–2MB，扫描版可能到 5MB；10MB 是给扫描件留的余量
MAX_RESUME_BYTES = 10 * 1024 * 1024


@router.post("/resume")
async def upload_resume(
    file: UploadFile = File(...),
    db: Session = Depends(get_session),
):
    """上传简历，返回落库 id 和一段预览。

    错误码分工（口径与其他端点一致，都是 {"detail": "..."}）：
      400 —— 文件本身不可用（空文件、格式不支持、解析出空文本）
      413 —— 超过 MAX_RESUME_BYTES
      500 —— 数据库写入失败；这里显式回滚并把异常写日志，只回一句通用提示，
              不把 SQL 细节透给客户端
    """
    # 带参数读：只读「上限 + 1」字节，超了立刻退出，不把整个文件读进内存
    data = await file.read(MAX_RESUME_BYTES + 1)
    if len(data) > MAX_RESUME_BYTES:
        raise HTTPException(413, f"文件超过 {MAX_RESUME_BYTES // 1024 // 1024} MB 上限")
    if not data:
        raise HTTPException(400, "空文件")

    try:
        text = parse(file.filename or "", data)
    except RuntimeError as e:        # parser 对不支持的扩展名/损坏文件抛 RuntimeError
        raise HTTPException(400, str(e))

    # 扫描件 PDF 解析成功但内容为空，这和「格式不支持」是两种失败，要分开告诉用户
    if not text.strip():
        raise HTTPException(400, "解析结果为空，可能是扫描件或加密 PDF")

    row = Resume(
        id=str(uuid.uuid4()),
        filename=(file.filename or "")[:255],
        text=text,
        char_count=len(text),
    )
    try:
        db.add(row)
        db.commit()
    except SQLAlchemyError:
        # 显式回滚，不依赖 get_session 关闭时的隐式行为——
        # 隐式回滚虽然也安全，但读代码的人看不出来这里有过一次事务
        db.rollback()
        logger.exception("简历入库失败")
        raise HTTPException(500, "保存失败，请稍后重试")
    return {
        "resume_id": row.id,
        "filename": row.filename,
        "char_count": row.char_count,
        # 只回开头 200 字：让用户确认「解析对了没」，又不至于把全文回两遍
        "preview": text.strip()[:200],
    }
