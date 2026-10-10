"""Worker task modules.

One module per job type, named after the `JobType` it runs: `app.workers.diagnostic` runs the
`diagnostic` jobs. The naming is the contract the enqueue publisher routes by — task name
`app.workers.{job_type}.process`, queue `jobs.{job_type}` — so a new job type arrives as a new module
here plus a `JobType` member and its migration, and nothing else changes.

Every task module follows the same shape: it registers its `process` task on the shared Celery app
(`app.worker.celery_app`), resolves job state only through the `JobService` (never through a repository,
and never through Celery's own result backend), and lets the service own the retry policy.
"""
