from functools import partial

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from .. import sample
from ..db import get_db
from ..models import Category, DataImport, ImportRow
from ..security import admin_only
from ..services import importer
from ..services.accounts import record
from ..web import go, make_slug, page, parse_local

router = APIRouter(prefix="/admin/imports", dependencies=[Depends(admin_only)])


def list_page(request: Request, db: Session, error: str | None = None, status: int = 200):
    rows = db.execute(select(DataImport, func.count(ImportRow.id)).outerjoin(ImportRow, ImportRow.import_id == DataImport.id)
                      .where(DataImport.filename != sample.NAME)
                      .options(joinedload(DataImport.created_by)).group_by(DataImport.id)
                      .order_by(DataImport.id.desc()).limit(50)).all()
    return page(request, "admin/imports.html", status=status, rows=rows, error=error)


def find(db: Session, import_id: int, *, for_update: bool = False) -> DataImport:
    query = select(DataImport).where(DataImport.id == import_id)
    batch = db.scalar(query.with_for_update() if for_update else query)
    if not batch:
        raise HTTPException(404)
    return batch


@router.get("")
def imports(request: Request, db: Session = Depends(get_db)):
    return list_page(request, db)


@router.get("/template.xlsx")
def template():
    return Response(importer.template_file(), headers={"Content-Disposition": 'attachment; filename="import-template.xlsx"'},
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.post("")
def upload(request: Request, file: UploadFile = File(), db: Session = Depends(get_db)):
    try:
        batch = importer.preview(db, request.state.user, file.filename or "", file.file.read(importer.MAX_BYTES + 1))
    except importer.BadWorkbook as problem:
        db.rollback()
        return list_page(request, db, str(problem), 422)
    db.commit()
    return go(f"/admin/imports/{batch.id}")


def detail_page(request: Request, db: Session, batch: DataImport, *, show="", error=None, status=200, undone=None):
    counts = dict(db.execute(select(ImportRow.status, func.count()).where(ImportRow.import_id == batch.id)
                             .group_by(ImportRow.status)).all())
    if show not in ("ok", "duplicate", "error"):
        show = "error" if counts.get("error") else "ok"
    earlier = db.scalar(select(DataImport).where(DataImport.file_hash == batch.file_hash, DataImport.id != batch.id,
                                                 DataImport.status == "confirmed").limit(1))
    return page(request, "admin/import_detail.html", status=status, batch=batch, counts=counts, show=show, error=error,
                earlier=earlier, undone=undone,
                new_events=importer.new_event_titles(db, batch) if batch.status == "preview" else [],
                categories=db.scalars(select(Category).order_by(Category.name)).all(),
                rows=db.scalars(select(ImportRow).where(ImportRow.import_id == batch.id, ImportRow.status == show)
                                .order_by(ImportRow.id).limit(200)).all())


@router.get("/{import_id}")
def detail(request: Request, import_id: int, show: str = "", db: Session = Depends(get_db)):
    return detail_page(request, db, find(db, import_id), show=show)


@router.post("/{import_id}/confirm")
def confirm(request: Request, import_id: int, event_date: str = Form(""), category_id: str = Form(""),
            db: Session = Depends(get_db)):
    batch = find(db, import_id, for_update=True)
    if batch.status != "preview":
        raise HTTPException(409, "This import has already been handled.")
    start = parse_local(event_date)
    category = db.get(Category, int(category_id)) if category_id.isascii() and category_id.isdigit() and len(category_id) < 8 else None
    if importer.new_event_titles(db, batch) and not (start and category):
        return detail_page(request, db, batch, status=422, error="Choose a date and category for the new events.")
    added = importer.confirm(db, batch, request.state.user, start, category, partial(make_slug, db))
    record(db, request.state.user, "import.confirmed", f"{batch.filename}: {added} registrations")
    db.commit()
    return go(f"/admin/imports/{batch.id}?m=imported")


@router.post("/{import_id}/undo")
def undo(request: Request, import_id: int, db: Session = Depends(get_db)):
    batch = find(db, import_id, for_update=True)
    if batch.status == "undone":
        raise HTTPException(409, "This import has already been undone.")
    result = importer.undo(db, batch)
    record(db, request.state.user, "import.undone", f"{batch.filename}: {result['registrations']} registrations removed")
    db.commit()
    return detail_page(request, db, batch, undone=result)
