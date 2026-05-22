from __future__ import annotations

from datetime import datetime, timezone
import os
import threading
from typing import Any, Dict, List, Optional

try:
    from sqlalchemy import create_engine, Column, Integer, String, Float, Text, DateTime
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm import declarative_base, sessionmaker
except Exception as exc:  # pragma: no cover
    create_engine = None  # type: ignore[assignment]
    Column = Integer = String = Float = Text = DateTime = None  # type: ignore[assignment]
    declarative_base = None  # type: ignore[assignment]
    sessionmaker = None  # type: ignore[assignment]
    SQLAlchemyError = Exception  # type: ignore[assignment]
    _SQLA_IMPORT_ERROR = str(exc)
else:
    _SQLA_IMPORT_ERROR = None

DB_URL = os.environ.get("NWP_DB_URL", "postgresql://nwpuser:nwp1234@localhost:5432/nwpdb")

_db_ready = False
_db_error: Optional[str] = None
_db_lock = threading.Lock()

engine = None
SessionLocal = None
Base = declarative_base() if declarative_base else None

# ── Models ────────────────────────────────────────────────────
if Base:
    class ModelRun(Base):
        __tablename__ = "model_runs"
        id          = Column(Integer, primary_key=True, autoincrement=True)
        model       = Column(String, nullable=False)
        run_type    = Column(String)
        start_time  = Column(DateTime, default=datetime.utcnow)
        end_time    = Column(DateTime)
        status      = Column(String, default="running")
        duration_s  = Column(Float)
        notes       = Column(Text)
        created_at  = Column(DateTime, default=datetime.utcnow)

    class PerformanceLog(Base):
        __tablename__ = "performance_logs"
        id          = Column(Integer, primary_key=True, autoincrement=True)
        model       = Column(String, nullable=False)
        component   = Column(String, nullable=False)
        duration_s  = Column(Float)
        memory_mb   = Column(Float)
        cpu_percent = Column(Float)
        timestamp   = Column(DateTime, default=datetime.utcnow)
        run_id      = Column(Integer)

    class VerificationLog(Base):
        __tablename__ = "verification_logs"
        id          = Column(Integer, primary_key=True, autoincrement=True)
        model       = Column(String, nullable=False)
        variable    = Column(String)
        rmse        = Column(Float)
        bias        = Column(Float)
        correlation = Column(Float)
        valid_time  = Column(String)
        timestamp   = Column(DateTime, default=datetime.utcnow)
        run_id      = Column(Integer)

# ── In-memory fallback ─────────────────────────────────────────
_mem_lock = threading.Lock()
_mem_run_id = 0
_mem_runs: Dict[int, Dict[str, Any]] = {}
_mem_perf_logs: List[Dict[str, Any]] = []
_mem_verif_logs: List[Dict[str, Any]] = []


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ensure_db() -> bool:
    """Initialize DB engine lazily. Never raises (keeps backend alive if DB is down)."""
    global engine, SessionLocal, _db_ready, _db_error
    if _db_ready:
        return True

    if create_engine is None or sessionmaker is None or Base is None:
        _db_error = _SQLA_IMPORT_ERROR or "SQLAlchemy not available"
        return False

    with _db_lock:
        if _db_ready:
            return True
        try:
            if engine is None:
                # Keep connect timeouts short so requests don't hang when DB is unavailable.
                engine = create_engine(
                    DB_URL,
                    pool_pre_ping=True,
                    connect_args={"connect_timeout": 2},
                )
                SessionLocal = sessionmaker(bind=engine)
            Base.metadata.create_all(engine)
            _db_ready = True
            _db_error = None
            return True
        except Exception as exc:
            _db_error = str(exc)
            return False

# ── Functions ─────────────────────────────────────────────────
def create_run(model: str, run_type: str = None, notes: str = None) -> dict:
    if _ensure_db() and SessionLocal:
        db = SessionLocal()
        try:
            run = ModelRun(model=model, run_type=run_type, notes=notes)
            db.add(run)
            db.commit()
            db.refresh(run)
            return {"run_id": run.id, "status": "created"}
        except Exception as exc:
            try:
                db.rollback()
            except Exception:
                pass
            # Fall back to in-memory if DB write fails (keeps API stable).
        finally:
            db.close()

    global _mem_run_id
    with _mem_lock:
        _mem_run_id += 1
        rid = _mem_run_id
        _mem_runs[rid] = {
            "id": rid,
            "model": model,
            "run_type": run_type,
            "start_time": _now_iso(),
            "end_time": None,
            "status": "running",
            "duration_s": None,
            "notes": notes,
            "created_at": _now_iso(),
        }
        return {"run_id": rid, "status": "created", "storage": "memory", "db_error": _db_error}

def finish_run(run_id: int, status: str = "completed", notes: str = None) -> dict:
    if _ensure_db() and SessionLocal:
        db = SessionLocal()
        try:
            run = db.query(ModelRun).filter(ModelRun.id == run_id).first()
            if not run:
                return {"error": f"Run {run_id} not found"}
            run.end_time   = datetime.utcnow()
            run.status     = status
            run.duration_s = (run.end_time - run.start_time).total_seconds()
            if notes:
                run.notes = notes
            db.commit()
            # read values before closing session
            result = {
                "run_id":     run_id,
                "status":     status,
                "duration_s": run.duration_s
            }
            return result
        except Exception:
            try:
                db.rollback()
            except Exception:
                pass
        finally:
            db.close()

    with _mem_lock:
        run = _mem_runs.get(run_id)
        if not run:
            return {"error": f"Run {run_id} not found"}
        run["end_time"] = _now_iso()
        run["status"] = status
        run["notes"] = notes or run.get("notes")
        return {"run_id": run_id, "status": status, "storage": "memory", "db_error": _db_error}

def get_runs(model: str = None, limit: int = 50) -> list:
    if _ensure_db() and SessionLocal:
        db = SessionLocal()
        try:
            q = db.query(ModelRun)
            if model:
                q = q.filter(ModelRun.model == model)
            runs = q.order_by(ModelRun.created_at.desc()).limit(limit).all()
            return [
                {
                    "id": r.id, "model": r.model, "run_type": r.run_type,
                    "start_time": str(r.start_time), "end_time": str(r.end_time),
                    "status": r.status, "duration_s": r.duration_s, "notes": r.notes
                }
                for r in runs
            ]
        except Exception:
            return []
        finally:
            db.close()

    with _mem_lock:
        runs = list(_mem_runs.values())
        if model:
            runs = [r for r in runs if r.get("model") == model]
        runs = sorted(runs, key=lambda r: r.get("created_at") or "", reverse=True)
        return runs[:limit]

def log_performance(model: str, component: str, duration_s: float,
                    memory_mb: float = None, cpu_percent: float = None,
                    run_id: int = None) -> dict:
    if _ensure_db() and SessionLocal:
        db = SessionLocal()
        try:
            log = PerformanceLog(model=model, component=component, duration_s=duration_s,
                                 memory_mb=memory_mb, cpu_percent=cpu_percent, run_id=run_id)
            db.add(log)
            db.commit()
            db.refresh(log)
            return {"log_id": log.id, "status": "logged"}
        except Exception:
            try:
                db.rollback()
            except Exception:
                pass
        finally:
            db.close()

    with _mem_lock:
        _mem_perf_logs.append(
            {
                "id": len(_mem_perf_logs) + 1,
                "model": model,
                "component": component,
                "duration_s": duration_s,
                "memory_mb": memory_mb,
                "cpu_percent": cpu_percent,
                "timestamp": _now_iso(),
                "run_id": run_id,
            }
        )
        return {"log_id": len(_mem_perf_logs), "status": "logged", "storage": "memory", "db_error": _db_error}

def get_performance(model: str = None, limit: int = 100) -> list:
    if _ensure_db() and SessionLocal:
        db = SessionLocal()
        try:
            q = db.query(PerformanceLog)
            if model:
                q = q.filter(PerformanceLog.model == model)
            logs = q.order_by(PerformanceLog.timestamp.desc()).limit(limit).all()
            return [
                {
                    "id": l.id, "model": l.model, "component": l.component,
                    "duration_s": l.duration_s, "memory_mb": l.memory_mb,
                    "cpu_percent": l.cpu_percent, "timestamp": str(l.timestamp),
                    "run_id": l.run_id
                }
                for l in logs
            ]
        except Exception:
            return []
        finally:
            db.close()

    with _mem_lock:
        logs = list(_mem_perf_logs)
        if model:
            logs = [l for l in logs if l.get("model") == model]
        logs = sorted(logs, key=lambda l: l.get("timestamp") or "", reverse=True)
        return logs[:limit]

def log_verification(model: str, variable: str, rmse: float,
                     bias: float, correlation: float,
                     valid_time: str = None, run_id: int = None) -> dict:
    if _ensure_db() and SessionLocal:
        db = SessionLocal()
        try:
            log = VerificationLog(model=model, variable=variable, rmse=rmse,
                                  bias=bias, correlation=correlation,
                                  valid_time=valid_time, run_id=run_id)
            db.add(log)
            db.commit()
            db.refresh(log)
            return {"log_id": log.id, "status": "logged"}
        except Exception:
            try:
                db.rollback()
            except Exception:
                pass
        finally:
            db.close()

    with _mem_lock:
        _mem_verif_logs.append(
            {
                "id": len(_mem_verif_logs) + 1,
                "model": model,
                "variable": variable,
                "rmse": rmse,
                "bias": bias,
                "correlation": correlation,
                "valid_time": valid_time,
                "timestamp": _now_iso(),
                "run_id": run_id,
            }
        )
        return {"log_id": len(_mem_verif_logs), "status": "logged", "storage": "memory", "db_error": _db_error}

def get_verification(model: str = None, limit: int = 100) -> list:
    if _ensure_db() and SessionLocal:
        db = SessionLocal()
        try:
            q = db.query(VerificationLog)
            if model:
                q = q.filter(VerificationLog.model == model)
            logs = q.order_by(VerificationLog.timestamp.desc()).limit(limit).all()
            return [
                {
                    "id": l.id, "model": l.model, "variable": l.variable,
                    "rmse": l.rmse, "bias": l.bias, "correlation": l.correlation,
                    "valid_time": l.valid_time, "timestamp": str(l.timestamp),
                    "run_id": l.run_id
                }
                for l in logs
            ]
        except Exception:
            return []
        finally:
            db.close()

    with _mem_lock:
        logs = list(_mem_verif_logs)
        if model:
            logs = [l for l in logs if l.get("model") == model]
        logs = sorted(logs, key=lambda l: l.get("timestamp") or "", reverse=True)
        return logs[:limit]
