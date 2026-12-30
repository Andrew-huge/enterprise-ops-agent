"""Enterprise knowledge base document upload, listing, and deletion endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from app.core.config import Settings, get_settings
from app.core.security import verify_api_token
from app.models.schemas import KnowledgeDocOut, KnowledgeUploadResponse
from app.services.rag_service import get_rag_service

router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"], dependencies=[Depends(verify_api_token)])

ALLOWED_EXTENSIONS = {".md", ".txt", ".pdf"}


@router.get("/docs", response_model=list[KnowledgeDocOut])
def list_knowledge_docs(settings: Settings = Depends(get_settings)) -> list[KnowledgeDocOut]:
    rag = get_rag_service(settings)
    return [KnowledgeDocOut(**doc) for doc in rag.list_documents()]


@router.post("/upload", response_model=KnowledgeUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_knowledge_doc(
    file: UploadFile = File(...),
    department: str = Form(default="企业运营部"),
    settings: Settings = Depends(get_settings),
) -> KnowledgeUploadResponse:
    filename = Path(file.filename or "untitled.txt").name
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"不支持的文件类型 '{suffix}'，当前支持：{sorted(ALLOWED_EXTENSIONS)}",
        )

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上传文件不能为空。")

    rag = get_rag_service(settings)
    text = rag.extract_text(filename, raw_bytes)
    try:
        result = rag.upsert_document(filename=filename, content=text, department=department.strip() or "企业运营部")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return KnowledgeUploadResponse(**result)


@router.delete("/docs/{doc_id}")
def delete_knowledge_doc(
    doc_id: str,
    settings: Settings = Depends(get_settings),
) -> dict[str, int | str]:
    rag = get_rag_service(settings)
    deleted = rag.delete_document(doc_id)
    if deleted == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"未找到文档 ID: {doc_id}")
    return {"doc_id": doc_id, "deleted_chunks": deleted}
