import logging

from rest_framework.decorators import api_view
from rest_framework.exceptions import ParseError, UnsupportedMediaType
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_202_ACCEPTED,
    HTTP_400_BAD_REQUEST,
    HTTP_500_INTERNAL_SERVER_ERROR,
)
from rest_framework.views import APIView

from .models import DocumentTask
from .serializers import (
    DocumentTaskDetailSerializer,
    TaskCreationOutcomeSerializer,
    TaskUploadSerializer,
)
from .services import TaskCreationError, create_document_task


logger = logging.getLogger(__name__)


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
