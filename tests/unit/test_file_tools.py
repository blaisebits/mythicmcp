"""Integration tests for file management MCP tools.

These tests verify that file management tools are properly registered
and configured through the MythicMCP server.
"""

from __future__ import annotations

import base64
from unittest.mock import AsyncMock, MagicMock, patch

import pytest



class TestFileModels:
    """Test file-related Pydantic models."""

    def test_upload_file_response_model(self):
        """Verify UploadFileResponse model exists and has required fields."""
        from mythicmcp.models import UploadFileResponse

        # Create a valid response
        response = UploadFileResponse(
            file_id="test-uuid-1234",
            filename="test.txt",
            message="Test message",
        )
        assert response.success is True
        assert response.file_id == "test-uuid-1234"
        assert response.filename == "test.txt"
        assert response.retrieved_at is not None

    def test_upload_file_error_response_model(self):
        """Verify UploadFileErrorResponse model exists and has required fields."""
        from mythicmcp.models import UploadFileErrorResponse

        response = UploadFileErrorResponse(
            error="Test error",
            error_type="test_error",
        )
        assert response.success is False
        assert response.error == "Test error"
        assert response.error_type == "test_error"

    def test_download_file_response_model(self):
        """Verify DownloadFileResponse model exists and has required fields."""
        from mythicmcp.models import DownloadFileResponse

        response = DownloadFileResponse(
            file_uuid="test-uuid-1234",
            filename="test.txt",
            content=base64.b64encode(b"test content").decode(),
            size_bytes=12,
        )
        assert response.success is True
        assert response.file_uuid == "test-uuid-1234"
        assert response.size_bytes == 12

    def test_download_file_error_response_model(self):
        """Verify DownloadFileErrorResponse model exists and has required fields."""
        from mythicmcp.models import DownloadFileErrorResponse

        response = DownloadFileErrorResponse(
            error="File not found",
            error_type="not_found",
            file_uuid="test-uuid",
        )
        assert response.success is False
        assert response.error_type == "not_found"

    def test_list_downloaded_files_response_model(self):
        """Verify ListDownloadedFilesResponse model exists and has required fields."""
        from mythicmcp.models import ListDownloadedFilesResponse

        response = ListDownloadedFilesResponse(
            files=[],
            count=0,
        )
        assert response.files == []
        assert response.count == 0
        assert response.retrieved_at is not None

    def test_list_uploaded_files_response_model(self):
        """Verify ListUploadedFilesResponse model exists and has required fields."""
        from mythicmcp.models import ListUploadedFilesResponse

        response = ListUploadedFilesResponse(
            files=[],
            count=0,
        )
        assert response.files == []
        assert response.count == 0
        assert response.retrieved_at is not None


class TestFileHelperFunctions:
    """Test file tool helper functions."""

    def test_base64_decode_valid(self):
        """Test base64 decoding of valid content."""
        from mythicmcp.tools.files import _decode_base64_content

        encoded = base64.b64encode(b"hello world").decode()
        decoded = _decode_base64_content(encoded)
        assert decoded == b"hello world"

    def test_base64_decode_allows_whitespace(self):
        """Whitespace/newlines in base64 are ignored."""
        from mythicmcp.tools.files import _decode_base64_content

        decoded = _decode_base64_content("aGVs\nbG8g\nd29y bGQ=")
        assert decoded == b"hello world"

    def test_base64_decode_invalid(self):
        """Test base64 decoding raises error for invalid content."""
        from mythicmcp.tools.files import InvalidBase64Error, _decode_base64_content

        with pytest.raises(InvalidBase64Error, match="chunk markers"):
            _decode_base64_content("not-valid-base64!!!")

    @pytest.mark.asyncio
    async def test_core_upload_file_accepts_local_file_path(self, tmp_path):
        """Local file path upload reads bytes and derives filename."""
        from mythicmcp.tools.files import core_upload_file

        sample = tmp_path / "sample.bin"
        sample.write_bytes(b"coff-bytes")

        mock_ctx = MagicMock()
        mock_ctx.request_context.lifespan_context.mythic = MagicMock()

        with patch("mythicmcp.tools.files.upload_file", new_callable=AsyncMock) as mock_upload:
            mock_upload.return_value.file_id = "uuid-1234"
            mock_upload.return_value.filename = "sample.bin"
            mock_upload.return_value.message = "ok"
            mock_upload.return_value.success = True

            await core_upload_file(mock_ctx, file_path=str(sample))

            mock_upload.assert_awaited_once()
            assert mock_upload.await_args.args[1] == "sample.bin"
            assert mock_upload.await_args.args[2] == b"coff-bytes"

    @pytest.mark.asyncio
    async def test_core_upload_file_rejects_conflicting_inputs(self):
        """content and file_path together should fail fast."""
        from mythicmcp.tools.files import core_upload_file

        mock_ctx = MagicMock()
        mock_ctx.request_context.lifespan_context.mythic = MagicMock()

        result = await core_upload_file(
            mock_ctx,
            filename="x.bin",
            content=base64.b64encode(b"abc").decode(),
            file_path="C:\\temp\\x.bin",
        )

        assert result.success is False
        assert result.error_type == "invalid_input"
        assert "either 'content' or 'file_path'" in result.error

    def test_file_exceptions_exist(self):
        """Verify all file exception classes exist."""
        from mythicmcp.tools.files import (
            ConnectionError,
            FileError,
            FileNotFoundError,
            FileUploadError,
            InvalidBase64Error,
            NoOperationError,
        )

        # Test exception messages
        e1 = FileNotFoundError("test-uuid")
        assert "test-uuid" in str(e1)

        e2 = FileUploadError("test.txt", "reason")
        assert "test.txt" in str(e2)
        assert "reason" in str(e2)

        e3 = InvalidBase64Error("details")
        assert "details" in str(e3)

        e4 = NoOperationError()
        assert "operation" in str(e4).lower()

        e5 = ConnectionError("details")
        assert "details" in str(e5)
