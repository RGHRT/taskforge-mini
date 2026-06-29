import logging

from django.shortcuts import render
from rest_framework.decorators import api_view
from rest_framework.exceptions import ParseError, UnsupportedMediaType
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_202_ACCEPTED,
    HTTP_400_BAD_REQUEST,
    HTTP_409_CONFLICT,
    HTTP_500_INTERNAL_SERVER_ERROR,
)
from rest_framework.views import APIView

from .models import DocumentTask
from .serializers import (
    DocumentTaskDetailSerializer,
    ResultQuerySerializer,
    TaskListQuerySerializer,
    TaskListResponseSerializer,
    TaskLogQuerySerializer,
    TaskLogResponseSerializer,
    TaskCreationOutcomeSerializer,
    TaskResultSerializer,
    TaskUploadSerializer,
)
from .selectors import (
    get_recent_task_logs,
    get_recent_tasks,
    get_task_and_result,
    get_task_by_task_id,
    get_task_summary,
)
from .services import TaskCreationError, create_document_task


logger = logging.getLogger(__name__)


def dashboard(request):
    return render(request, "tasks/dashboard.html")


@api_view(["GET"])
def health_check(request):
    return Response({"status": "ok", "service": "taskforge-mini"})


def error_response(code: str, message: str, status_code: int) -> Response:
    return Response(
        {"error": {"code": code, "message": message}},
        status=status_code,
    )


class TaskCreateView(APIView):
    parser_classes = (MultiPartParser, FormParser)

    def handle_exception(self, exc):
        if isinstance(exc, (ParseError, UnsupportedMediaType)):
            return error_response(
                "INVALID_REQUEST",
                str(exc.detail),
                HTTP_400_BAD_REQUEST,
            )
        return super().handle_exception(exc)

    def get(self, request):
        query_serializer = TaskListQuerySerializer(data=request.query_params)
        if not query_serializer.is_valid():
            return error_response(
                "INVALID_QUERY_PARAMETER",
                str(query_serializer.errors["status"][0]),
                HTTP_400_BAD_REQUEST,
            )

        status_value = query_serializer.validated_data.get("status")
        response_serializer = TaskListResponseSerializer(
            {
                "summary": get_task_summary(),
                "tasks": get_recent_tasks(status_value),
            }
        )
        return Response(response_serializer.data)

    def post(self, request):
        serializer = TaskUploadSerializer(data=request.data)
        if not serializer.is_valid():
            if "file" in serializer.errors:
                file_error = serializer.errors["file"][0]
                code = (
                    "FILE_REQUIRED"
                    if getattr(file_error, "code", "") == "required"
                    else "INVALID_REQUEST"
                )
                return error_response(code, str(file_error), HTTP_400_BAD_REQUEST)
            if "processing_type" in serializer.errors:
                return error_response(
                    "INVALID_PROCESSING_TYPE",
                    str(serializer.errors["processing_type"][0]),
                    HTTP_400_BAD_REQUEST,
                )
            first_error = next(iter(serializer.errors.values()))[0]
            return error_response(
                "INVALID_REQUEST",
                str(first_error),
                HTTP_400_BAD_REQUEST,
            )

        try:
            outcome = create_document_task(
                uploaded_file=serializer.validated_data["file"],
                processing_type=serializer.validated_data["processing_type"],
                force_fail_once=serializer.validated_data["force_fail_once"],
            )
        except TaskCreationError as exc:
            return error_response(exc.code, exc.message, HTTP_400_BAD_REQUEST)
        except Exception:
            logger.exception("Unexpected error while creating a document task")
            return error_response(
                "INTERNAL_ERROR",
                "The task could not be created.",
                HTTP_500_INTERNAL_SERVER_ERROR,
            )

        response_serializer = TaskCreationOutcomeSerializer(outcome)
        return Response(
            response_serializer.data,
            status=HTTP_200_OK if outcome.reused else HTTP_202_ACCEPTED,
        )


class TaskDetailView(APIView):
    def get(self, request, task_id: str):
        task = DocumentTask.objects.filter(task_id=task_id).first()
        if task is None:
            return error_response(
                "TASK_NOT_FOUND",
                "The requested task does not exist.",
                404,
            )
        return Response(DocumentTaskDetailSerializer(task).data)


class TaskResultView(APIView):
    def get(self, request, task_id: str):
        query_serializer = ResultQuerySerializer(data=request.query_params)
        if not query_serializer.is_valid():
            return error_response(
                "INVALID_QUERY_PARAMETER",
                str(query_serializer.errors["include_full_text"][0]),
                HTTP_400_BAD_REQUEST,
            )

        task, result = get_task_and_result(task_id)
        if task is None:
            return error_response(
                "TASK_NOT_FOUND",
                "The requested task does not exist.",
                404,
            )
        if task.status != DocumentTask.Status.SUCCESS:
            return error_response(
                "RESULT_NOT_READY",
                "The task has not completed successfully.",
                HTTP_409_CONFLICT,
            )
        if result is None:
            return error_response(
                "RESULT_NOT_FOUND",
                "The successful task has no stored result.",
                404,
            )

        response_serializer = TaskResultSerializer(
            result,
            context={
                "include_full_text": query_serializer.validated_data[
                    "include_full_text"
                ]
            },
        )
        return Response(response_serializer.data)


class TaskLogView(APIView):
    def get(self, request, task_id: str):
        query_serializer = TaskLogQuerySerializer(data=request.query_params)
        if not query_serializer.is_valid():
            return error_response(
                "INVALID_QUERY_PARAMETER",
                str(query_serializer.errors["level"][0]),
                HTTP_400_BAD_REQUEST,
            )

        task = get_task_by_task_id(task_id)
        if task is None:
            return error_response(
                "TASK_NOT_FOUND",
                "The requested task does not exist.",
                404,
            )
        logs = get_recent_task_logs(
            task,
            query_serializer.validated_data.get("level"),
        )
        response_serializer = TaskLogResponseSerializer(
            {"task_id": task.task_id, "logs": logs}
        )
        return Response(response_serializer.data)
