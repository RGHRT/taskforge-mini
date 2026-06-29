# TaskForge Mini Development Guide

## Product Goal

TaskForge Mini is a compact asynchronous document-processing console built as a backend-engineering internship demo.

A user uploads a PDF or TXT file. The web service creates a task immediately, a background worker processes the file asynchronously, and the dashboard displays progress, retry history, logs, and basic document statistics.

The core value is reliable task lifecycle management rather than document AI accuracy.

## Time Constraint

The complete MVP must be achievable within two days.

Prefer a small, stable and demonstrable implementation over a broad production-scale architecture.

## Tech Stack

* Python 3.11
* Django
* Django REST Framework
* Celery
* Redis
* SQLite
* PyMuPDF
* Django Templates
* Bootstrap
* Docker Compose

## Required MVP Features

1. Upload PDF and TXT files.
2. Validate file type and file size.
3. Calculate a SHA-256 file hash.
4. Create an asynchronous document-processing task.
5. Return the task ID immediately.
6. Persist task status and progress in SQLite.
7. Process tasks through a Celery worker.
8. Extract text and basic document statistics.
9. Display progress through HTTP polling.
10. Distinguish temporary errors from permanent errors.
11. Automatically retry temporary errors.
12. Support a force_fail_once switch for retry demonstrations.
13. Reuse successful results for duplicate files.
14. Record task lifecycle events in task logs.
15. Display task results and logs in one dashboard.

## Data Models

Use three focused models:

* DocumentTask
* TaskResult
* TaskLog

Do not store uploaded binary file content directly in SQLite.

## Task States

Use these explicit states:

* PENDING
* QUEUED
* RUNNING
* RETRYING
* SUCCESS
* FAILED

Prevent unreasonable state transitions where practical.

## API Scope

The MVP only needs:

* POST /api/tasks/
* GET /api/tasks/
* GET /api/tasks/{task_id}/
* GET /api/tasks/{task_id}/result/
* POST /api/tasks/{task_id}/retry/

Use consistent JSON error responses.

## Non-goals

Do not add:

* User registration or login
* JWT
* MySQL or PostgreSQL
* RabbitMQ
* MinIO
* Kubernetes
* Microservices
* React or Vue
* Node.js build tools
* WebSocket
* OCR
* Large language model APIs
* Complex permissions
* Cloud deployment

## Engineering Rules

* Read existing files before modifying them.
* Make small and reviewable changes.
* Implement only one development stage per request.
* Keep Django views thin.
* Put business logic in service-layer modules.
* Add type hints to service-layer functions.
* Never silently ignore exceptions.
* Store authoritative task state in SQLite.
* Do not return complete extracted text in task-list responses.
* Explain every newly added dependency.
* Run relevant tests after every feature.
* Report all changed files and test results.
* Do not rewrite working files unnecessarily.
* Do not modify files outside D:\taskforge-mini.

## Required Codex Report

After each task, report:

1. Files created or modified.
2. Main implementation decisions.
3. Commands executed.
4. Test results.
5. Remaining risks or incomplete items.
