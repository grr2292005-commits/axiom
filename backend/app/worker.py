from __future__ import annotations

from celery import Celery
from app.config import settings
from app.services.pipeline import run_job_sync

celery_app = Celery(
    "dmie",
    broker=settings.redis_url,
    backend=settings.redis_url,
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
)


@celery_app.task(name="dmie.process_crawl_job", bind=True, max_retries=2)
def process_crawl_job_task(self, job_id: int, run_search_enrichment: bool = False):
    run_job_sync(job_id, run_search_enrichment=run_search_enrichment)
    return {"job_id": job_id, "status": "finished"}


def enqueue_job(job_id: int, background_tasks=None, run_search_enrichment: bool = False) -> str:
    """Dispatch via Celery when QUEUE_MODE=celery, else FastAPI BackgroundTasks / thread."""
    if settings.queue_mode.lower() == "celery":
        process_crawl_job_task.delay(job_id, run_search_enrichment)
        return "celery"
    if background_tasks is not None:
        background_tasks.add_task(run_job_sync, job_id, run_search_enrichment)
        return "background"
    import threading
    t = threading.Thread(target=run_job_sync, args=(job_id, run_search_enrichment), daemon=True)
    t.start()
    return "thread"
