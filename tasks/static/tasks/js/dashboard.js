"use strict";

const POLL_INTERVAL_MS = 2000;
const NETWORK_NOTICE_COOLDOWN_MS = 10000;
const FINAL_STATUSES = new Set(["SUCCESS", "FAILED"]);
const STATUS_CLASS = {
    PENDING: "status-pending",
    QUEUED: "status-queued",
    RUNNING: "status-running",
    RETRYING: "status-retrying",
    SUCCESS: "status-success",
    FAILED: "status-failed",
};

const state = {
    pollTimer: null,
    listRequestInFlight: false,
    detailRequestInFlight: false,
    activeDetailTaskId: null,
    activeDetailStatus: null,
    taskFingerprint: "",
    lastNetworkNotice: "",
    lastNetworkNoticeAt: 0,
};

class ApiError extends Error {
    constructor(message, code, status) {
        super(message);
        this.name = "ApiError";
        this.code = code;
        this.status = status;
    }
}

function byId(id) {
    return document.getElementById(id);
}

async function requestJson(url, options = {}) {
    const response = await fetch(url, {
        credentials: "same-origin",
        ...options,
    });
    let data = {};
    try {
        data = await response.json();
    } catch (error) {
        if (!response.ok) {
            throw new ApiError("服务返回了无法识别的响应", "INVALID_RESPONSE", response.status);
        }
    }
    if (!response.ok) {
        const apiError = data && data.error ? data.error : {};
        throw new ApiError(
            apiError.message || `请求失败（HTTP ${response.status}）`,
            apiError.code || "REQUEST_FAILED",
            response.status,
        );
    }
    return { data, status: response.status };
}

function showAlert(element, message, level) {
    element.textContent = message;
    element.className = `alert alert-${level}`;
}

function hideAlert(element) {
    element.textContent = "";
    element.className = "alert d-none";
}

function reportNetworkProblem(message) {
    const now = Date.now();
    if (
        state.lastNetworkNotice === message
        && now - state.lastNetworkNoticeAt < NETWORK_NOTICE_COOLDOWN_MS
    ) {
        return;
    }
    state.lastNetworkNotice = message;
    state.lastNetworkNoticeAt = now;
    showAlert(byId("network-message"), message, "warning");
}

function clearNetworkProblem() {
    state.lastNetworkNotice = "";
    hideAlert(byId("network-message"));
}

function formatDate(value) {
    if (!value) {
        return "-";
    }
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "-" : date.toLocaleString();
}

function formatFileSize(bytes) {
    const size = Number(bytes) || 0;
    if (size >= 1024 * 1024) {
        return `${(size / (1024 * 1024)).toFixed(2)} MB`;
    }
    if (size >= 1024) {
        return `${(size / 1024).toFixed(1)} KB`;
    }
    return `${size} B`;
}

function createStatusBadge(status) {
    const badge = document.createElement("span");
    badge.className = `status-badge ${STATUS_CLASS[status] || "status-pending"}`;
    badge.textContent = status || "UNKNOWN";
    return badge;
}

async function checkHealth() {
    const dot = byId("service-dot");
    const label = byId("service-label");
    try {
        const { data } = await requestJson("/api/health/");
        const healthy = data.status === "ok";
        dot.className = `service-dot ${healthy ? "is-healthy" : "is-unavailable"}`;
        label.textContent = healthy ? "服务正常" : "服务不可用";
    } catch (error) {
        dot.className = "service-dot is-unavailable";
        label.textContent = "服务不可用";
        reportNetworkProblem("无法连接健康检查接口，请确认Web服务状态。")
    }
}

function renderSummary(summary) {
    const processing = (
        Number(summary.pending || 0)
        + Number(summary.queued || 0)
        + Number(summary.running || 0)
        + Number(summary.retrying || 0)
    );
    byId("metric-total").textContent = String(summary.total || 0);
    byId("metric-processing").textContent = String(processing);
    byId("metric-success").textContent = String(summary.success || 0);
    byId("metric-failed").textContent = String(summary.failed || 0);
}

function createActionButton(label, action, taskId, disabled = false) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn-sm btn-outline-secondary";
    button.textContent = label;
    button.dataset.action = action;
    button.dataset.taskId = taskId;
    button.disabled = disabled;
    return button;
}

function renderTasks(tasks) {
    const body = byId("task-table-body");
    const fragment = document.createDocumentFragment();
    if (!tasks.length) {
        const row = document.createElement("tr");
        const cell = document.createElement("td");
        cell.colSpan = 7;
        cell.className = "empty-state";
        cell.textContent = "还没有符合条件的任务。上传一份文档开始演示吧。";
        row.appendChild(cell);
        fragment.appendChild(row);
        body.replaceChildren(fragment);
        return;
    }

    tasks.forEach((task) => {
        const row = document.createElement("tr");
        if (task.status === "FAILED") {
            row.classList.add("task-failed");
        }

        const fileCell = document.createElement("td");
        const fileName = document.createElement("span");
        fileName.className = "file-name";
        fileName.textContent = task.original_filename;
        fileName.title = task.original_filename;
        const fileMeta = document.createElement("small");
        fileMeta.className = "text-secondary";
        fileMeta.textContent = `${String(task.file_type).toUpperCase()} · ${formatFileSize(task.file_size)}`;
        fileCell.append(fileName, fileMeta);

        const idCell = document.createElement("td");
        const taskCode = document.createElement("code");
        taskCode.className = "task-id";
        taskCode.textContent = task.task_id;
        idCell.appendChild(taskCode);

        const statusCell = document.createElement("td");
        statusCell.appendChild(createStatusBadge(task.status));

        const progressCell = document.createElement("td");
        const progressTop = document.createElement("div");
        progressTop.className = "d-flex justify-content-between mb-1";
        const step = document.createElement("span");
        step.className = "progress-caption text-truncate";
        step.textContent = task.current_step || "-";
        step.title = task.current_step || "";
        const percent = document.createElement("span");
        percent.className = "progress-caption";
        const safeProgress = Math.max(0, Math.min(100, Number(task.progress) || 0));
        percent.textContent = `${safeProgress}%`;
        progressTop.append(step, percent);
        const progress = document.createElement("div");
        progress.className = "progress task-progress";
        const progressBar = document.createElement("div");
        progressBar.className = `progress-bar${task.status === "FAILED" ? " bg-danger" : ""}`;
        progressBar.style.width = `${safeProgress}%`;
        progressBar.setAttribute("role", "progressbar");
        progressBar.setAttribute("aria-valuenow", String(safeProgress));
        progressBar.setAttribute("aria-valuemin", "0");
        progressBar.setAttribute("aria-valuemax", "100");
        progress.appendChild(progressBar);
        progressCell.append(progressTop, progress);

        const retryCell = document.createElement("td");
        retryCell.textContent = `${task.retry_count}/${task.max_retries}`;

        const createdCell = document.createElement("td");
        createdCell.textContent = formatDate(task.created_at);

        const actionCell = document.createElement("td");
        const actions = document.createElement("div");
        actions.className = "table-actions";
        actions.append(
            createActionButton("详情", "detail", task.task_id),
            createActionButton("结果", "result", task.task_id, task.status !== "SUCCESS"),
            createActionButton("日志", "logs", task.task_id),
        );
        actionCell.appendChild(actions);

        row.append(fileCell, idCell, statusCell, progressCell, retryCell, createdCell, actionCell);
        fragment.appendChild(row);
    });
    body.replaceChildren(fragment);
}

async function loadTasks({ silent = false } = {}) {
    if (state.listRequestInFlight) {
        return;
    }
    state.listRequestInFlight = true;
    const statusFilter = byId("status-filter").value;
    const query = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : "";
    try {
        const { data } = await requestJson(`/api/tasks/${query}`);
        renderSummary(data.summary || {});
        const fingerprint = JSON.stringify(data.tasks || []);
        if (fingerprint !== state.taskFingerprint) {
            state.taskFingerprint = fingerprint;
            renderTasks(data.tasks || []);
        }
        byId("last-updated-time").textContent = new Date().toLocaleTimeString();
        clearNetworkProblem();
        if (
            state.activeDetailTaskId
            && !FINAL_STATUSES.has(state.activeDetailStatus)
        ) {
            void loadTaskDetail(state.activeDetailTaskId, false);
        }
    } catch (error) {
        const message = error instanceof ApiError ? error.message : "网络连接异常";
        reportNetworkProblem(`任务数据更新失败：${message}`);
        if (!silent && !state.taskFingerprint) {
            renderTasks([]);
        }
    } finally {
        state.listRequestInFlight = false;
    }
}

function setButtonLoading(button, loading, loadingLabel = "处理中") {
    button.disabled = loading;
    const label = button.querySelector(".button-label");
    const spinner = button.querySelector(".spinner-border");
    if (label) {
        if (!button.dataset.defaultLabel) {
            button.dataset.defaultLabel = label.textContent;
        }
        label.textContent = loading ? loadingLabel : button.dataset.defaultLabel;
    }
    if (spinner) {
        spinner.classList.toggle("d-none", !loading);
    }
}

async function submitUpload(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const fileInput = byId("document-file");
    const message = byId("upload-message");
    const button = byId("upload-button");
    const file = fileInput.files[0];
    hideAlert(message);
    if (!file) {
        showAlert(message, "请选择PDF或TXT文件。", "danger");
        return;
    }
    if (file.size > 10 * 1024 * 1024) {
        showAlert(message, "文件不能超过10MB。", "danger");
        return;
    }

    setButtonLoading(button, true, "上传中");
    try {
        const formData = new FormData(form);
        const csrfToken = form.querySelector("[name=csrfmiddlewaretoken]").value;
        const { data, status } = await requestJson("/api/tasks/", {
            method: "POST",
            headers: { "X-CSRFToken": csrfToken },
            body: formData,
        });
        const successText = status === 200 && data.reused
            ? `任务 ${data.task_id} 命中历史结果，无需重复处理。`
            : `任务 ${data.task_id} 已创建并进入异步队列。`;
        showAlert(message, successText, "success");
        fileInput.value = "";
        await loadTasks();
    } catch (error) {
        const code = error instanceof ApiError ? error.code : "NETWORK_ERROR";
        const detail = error instanceof ApiError ? error.message : "无法连接服务，请稍后重试。";
        showAlert(message, `${detail}（${code}）`, "danger");
    } finally {
        setButtonLoading(button, false);
    }
}

function modalInstance(id) {
    if (!window.bootstrap || !window.bootstrap.Modal) {
        reportNetworkProblem("Bootstrap资源未加载，暂时无法打开弹窗。")
        return null;
    }
    return window.bootstrap.Modal.getOrCreateInstance(byId(id));
}

function showModalLoading(bodyId, text) {
    const body = byId(bodyId);
    const paragraph = document.createElement("p");
    paragraph.className = "text-secondary mb-0 py-4 text-center";
    paragraph.textContent = text;
    body.replaceChildren(paragraph);
}

function renderModalError(bodyId, message) {
    const body = byId(bodyId);
    const alert = document.createElement("div");
    alert.className = "alert alert-danger mb-0";
    alert.textContent = message;
    body.replaceChildren(alert);
}

function appendDetailItem(grid, label, value, valueNode = null) {
    const wrapper = document.createElement("div");
    wrapper.className = "detail-item";
    const term = document.createElement("dt");
    term.textContent = label;
    const description = document.createElement("dd");
    if (valueNode) {
        description.appendChild(valueNode);
    } else {
        description.textContent = value === null || value === undefined || value === "" ? "-" : String(value);
    }
    wrapper.append(term, description);
    grid.appendChild(wrapper);
}

function renderTaskDetail(task) {
    const body = byId("detail-modal-body");
    const grid = document.createElement("dl");
    grid.className = "detail-grid mb-0";
    appendDetailItem(grid, "任务编号", task.task_id);
    appendDetailItem(grid, "文件名", task.original_filename);
    appendDetailItem(grid, "文件类型", String(task.file_type).toUpperCase());
    appendDetailItem(grid, "文件大小", formatFileSize(task.file_size));
    appendDetailItem(grid, "状态", null, createStatusBadge(task.status));
    appendDetailItem(grid, "当前进度", `${task.progress}%`);
    appendDetailItem(grid, "当前步骤", task.current_step);
    appendDetailItem(grid, "重试次数", `${task.retry_count}/${task.max_retries}`);
    appendDetailItem(grid, "命中缓存", task.cache_hit ? "是" : "否");
    appendDetailItem(grid, "错误信息", task.error_message);
    appendDetailItem(grid, "创建时间", formatDate(task.created_at));
    appendDetailItem(grid, "开始时间", formatDate(task.started_at));
    appendDetailItem(grid, "完成时间", formatDate(task.finished_at));
    body.replaceChildren(grid);
}

async function loadTaskDetail(taskId, showModal = true) {
    if (state.detailRequestInFlight) {
        return;
    }
    state.detailRequestInFlight = true;
    if (showModal) {
        state.activeDetailTaskId = taskId;
        showModalLoading("detail-modal-body", "正在加载任务详情…");
        const modal = modalInstance("detail-modal");
        if (modal) {
            modal.show();
        }
    }
    try {
        const { data } = await requestJson(`/api/tasks/${encodeURIComponent(taskId)}/`);
        state.activeDetailStatus = data.status;
        if (state.activeDetailTaskId === taskId) {
            renderTaskDetail(data);
        }
    } catch (error) {
        if (state.activeDetailTaskId === taskId) {
            renderModalError("detail-modal-body", error.message || "任务详情加载失败。")
        }
    } finally {
        state.detailRequestInFlight = false;
    }
}

function renderTaskResult(result) {
    const body = byId("result-modal-body");
    const fragment = document.createDocumentFragment();
    const grid = document.createElement("dl");
    grid.className = "detail-grid mb-4";
    appendDetailItem(grid, "页数", result.page_count);
    appendDetailItem(grid, "字符数", result.character_count);
    appendDetailItem(grid, "词数", result.word_count);
    appendDetailItem(grid, "任务状态", result.status, createStatusBadge(result.status));
    fragment.appendChild(grid);

    const keywordTitle = document.createElement("h3");
    keywordTitle.className = "h6";
    keywordTitle.textContent = "关键词";
    const keywordList = document.createElement("div");
    keywordList.className = "keyword-list mb-4";
    const keywords = Array.isArray(result.keywords) ? result.keywords : [];
    if (keywords.length) {
        keywords.forEach((keyword) => {
            const chip = document.createElement("span");
            chip.className = "keyword-chip";
            chip.textContent = `${keyword.word} · ${keyword.count}`;
            keywordList.appendChild(chip);
        });
    } else {
        const empty = document.createElement("span");
        empty.className = "text-secondary small";
        empty.textContent = "暂无关键词";
        keywordList.appendChild(empty);
    }
    fragment.append(keywordTitle, keywordList);

    const previewTitle = document.createElement("h3");
    previewTitle.className = "h6";
    previewTitle.textContent = "文本预览";
    const preview = document.createElement("div");
    preview.className = "text-preview";
    preview.textContent = result.text_preview || "暂无可提取文本";
    fragment.append(previewTitle, preview);
    body.replaceChildren(fragment);
}

async function loadTaskResult(taskId) {
    showModalLoading("result-modal-body", "正在加载解析结果…");
    const modal = modalInstance("result-modal");
    if (modal) {
        modal.show();
    }
    try {
        const { data } = await requestJson(`/api/tasks/${encodeURIComponent(taskId)}/result/`);
        renderTaskResult(data);
    } catch (error) {
        renderModalError("result-modal-body", error.message || "解析结果加载失败。")
    }
}

function renderTaskLogs(payload) {
    const body = byId("logs-modal-body");
    const logs = Array.isArray(payload.logs) ? payload.logs : [];
    if (!logs.length) {
        const empty = document.createElement("p");
        empty.className = "text-secondary text-center py-4 mb-0";
        empty.textContent = "该任务暂时没有日志。";
        body.replaceChildren(empty);
        return;
    }
    const timeline = document.createElement("ol");
    timeline.className = "log-timeline";
    logs.forEach((log) => {
        const item = document.createElement("li");
        item.className = `log-entry log-${String(log.level).toLowerCase()}`;
        const meta = document.createElement("div");
        meta.className = "log-meta";
        const level = document.createElement("span");
        level.className = "log-level";
        level.textContent = log.level;
        const timestamp = document.createElement("time");
        timestamp.textContent = formatDate(log.created_at);
        meta.append(level, timestamp);
        const message = document.createElement("p");
        message.className = "log-message";
        message.textContent = log.message;
        item.append(meta, message);
        timeline.appendChild(item);
    });
    body.replaceChildren(timeline);
}

async function loadTaskLogs(taskId) {
    showModalLoading("logs-modal-body", "正在加载任务日志…");
    const modal = modalInstance("logs-modal");
    if (modal) {
        modal.show();
    }
    try {
        const { data } = await requestJson(`/api/tasks/${encodeURIComponent(taskId)}/logs/`);
        renderTaskLogs(data);
    } catch (error) {
        renderModalError("logs-modal-body", error.message || "任务日志加载失败。")
    }
}

async function handleTaskAction(event) {
    const button = event.target.closest("button[data-action]");
    if (!button || button.disabled) {
        return;
    }
    button.disabled = true;
    try {
        if (button.dataset.action === "detail") {
            await loadTaskDetail(button.dataset.taskId, true);
        } else if (button.dataset.action === "result") {
            await loadTaskResult(button.dataset.taskId);
        } else if (button.dataset.action === "logs") {
            await loadTaskLogs(button.dataset.taskId);
        }
    } finally {
        button.disabled = false;
    }
}

function startPolling() {
    if (state.pollTimer !== null) {
        return;
    }
    state.pollTimer = window.setInterval(() => {
        if (!document.hidden) {
            void loadTasks({ silent: true });
        }
    }, POLL_INTERVAL_MS);
}

function stopPolling() {
    if (state.pollTimer !== null) {
        window.clearInterval(state.pollTimer);
        state.pollTimer = null;
    }
}

async function manualRefresh() {
    const button = byId("refresh-button");
    button.disabled = true;
    try {
        await Promise.allSettled([checkHealth(), loadTasks()]);
    } finally {
        button.disabled = false;
    }
}

function initializeDashboard() {
    byId("upload-form").addEventListener("submit", submitUpload);
    byId("refresh-button").addEventListener("click", manualRefresh);
    byId("status-filter").addEventListener("change", () => {
        state.taskFingerprint = "";
        void loadTasks();
    });
    byId("task-table-body").addEventListener("click", handleTaskAction);
    byId("detail-modal").addEventListener("hidden.bs.modal", () => {
        state.activeDetailTaskId = null;
        state.activeDetailStatus = null;
    });
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) {
            void loadTasks({ silent: true });
        }
    });
    window.addEventListener("beforeunload", stopPolling);
    void checkHealth();
    void loadTasks();
    startPolling();
}

document.addEventListener("DOMContentLoaded", initializeDashboard);
