(function () {
    "use strict";

    // ── DOM refs ────────────────────────────────────────────
    const chatArea = document.getElementById("chatArea");
    const emptyState = document.getElementById("emptyState");
    const questionInput = document.getElementById("questionInput");
    const sendBtn = document.getElementById("sendBtn");
    const userSelect = document.getElementById("userSelect");
    const userBadge = document.getElementById("userBadge");

    // Templates
    const userMsgTpl = document.getElementById("userMsgTemplate");
    const aiMsgTpl = document.getElementById("aiMsgTemplate");
    const loadingTpl = document.getElementById("loadingTemplate");
    const errorTpl = document.getElementById("errorTemplate");

    // ── State ───────────────────────────────────────────────
    let isLoading = false;
    let loadingEl = null;

    // ── Configure marked ────────────────────────────────────
    if (typeof marked !== "undefined") {
        marked.setOptions({
            breaks: true,
            gfm: true,
        });
    }

    // ── Helpers ─────────────────────────────────────────────
    function formatTime() {
        const now = new Date();
        return (
            String(now.getHours()).padStart(2, "0") +
            ":" +
            String(now.getMinutes()).padStart(2, "0")
        );
    }

    function hideEmptyState() {
        if (emptyState) {
            emptyState.style.display = "none";
        }
        chatArea.classList.add("has-messages");
    }

    function scrollToBottom() {
        requestAnimationFrame(() => {
            chatArea.scrollTo({
                top: chatArea.scrollHeight,
                behavior: "smooth",
            });
        });
    }

    // ── Message rendering ───────────────────────────────────
    function createUserMessage(text) {
        const clone = userMsgTpl.content.cloneNode(true);
        clone.querySelector(".user-bubble").textContent = text;
        clone.querySelector(".msg-time").textContent = formatTime();
        return clone;
    }

    function createAIMessage(markdown) {
        const clone = aiMsgTpl.content.cloneNode(true);
        const body = clone.querySelector(".markdown-body");
        if (typeof marked !== "undefined") {
            body.innerHTML = marked.parse(markdown);
        } else {
            body.textContent = markdown;
        }
        clone.querySelector(".msg-time").textContent = formatTime();
        return clone;
    }

    function createLoadingMessage() {
        return loadingTpl.content.cloneNode(true);
    }

    function createErrorMessage(text) {
        const clone = errorTpl.content.cloneNode(true);
        clone.querySelector(".error-bubble").textContent = text;
        clone.querySelector(".msg-time").textContent = formatTime();
        return clone;
    }

    function addMessage(node) {
        chatArea.appendChild(node);
        scrollToBottom();
    }

    function removeLoading() {
        if (loadingEl && loadingEl.parentNode) {
            loadingEl.parentNode.removeChild(loadingEl);
        }
        loadingEl = null;
    }

    // ── API call ────────────────────────────────────────────
    async function sendQuestion(question) {
        try {
            const openId = userSelect ? userSelect.value : "";
            const body = { question };
            if (openId) {
                body.feishu_open_id = openId;
            }
            const resp = await fetch("/api/chat", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(body),
            });
            if (!resp.ok) {
                const errData = await resp.json().catch(() => ({}));
                throw new Error(errData.detail || `请求失败 (${resp.status})`);
            }
            const data = await resp.json();
            return data;
        } catch (err) {
            if (err.message.includes("Failed to fetch") || err.message.includes("NetworkError")) {
                throw new Error("无法连接服务器，请确认后端已启动。");
            }
            throw err;
        }
    }

    // ── Main flow ───────────────────────────────────────────
    async function handleSend() {
        if (isLoading) return;

        const question = questionInput.value.trim();
        if (!question) {
            questionInput.focus();
            return;
        }

        isLoading = true;
        sendBtn.disabled = true;
        questionInput.value = "";
        questionInput.style.height = "auto";
        hideEmptyState();

        addMessage(createUserMessage(question));

        loadingEl = createLoadingMessage();
        addMessage(loadingEl);
        scrollToBottom();

        try {
            const result = await sendQuestion(question);
            removeLoading();
            addMessage(createAIMessage(result.markdown));
        } catch (err) {
            removeLoading();
            addMessage(createErrorMessage("❌ " + err.message));
        } finally {
            isLoading = false;
            sendBtn.disabled = false;
            questionInput.focus();
        }
    }

    // ── Event listeners ─────────────────────────────────────
    sendBtn.addEventListener("click", handleSend);

    questionInput.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            handleSend();
        }
    });

    // Auto-resize textarea
    questionInput.addEventListener("input", function () {
        this.style.height = "auto";
        this.style.height = Math.min(this.scrollHeight, 120) + "px";
    });

    // Quick prompt buttons
    chatArea.addEventListener("click", function (e) {
        const btn = e.target.closest(".quick-prompt");
        if (!btn) return;
        const query = btn.dataset.query;
        if (query) {
            questionInput.value = query;
            questionInput.style.height = "auto";
            questionInput.style.height =
                Math.min(questionInput.scrollHeight, 120) + "px";
            handleSend();
        }
    });

    // ── User list loading ────────────────────────────────────
    async function loadUsers() {
        if (!userSelect) return;
        try {
            const resp = await fetch("/api/users");
            if (!resp.ok) return;
            const users = await resp.json();
            if (!users || users.length === 0) {
                userBadge.textContent = "无飞书用户";
                userBadge.classList.add("visible", "loading");
                return;
            }
            users.forEach(function (u) {
                const opt = document.createElement("option");
                opt.value = u.feishu_open_id;
                opt.textContent = u.nickname || u.feishu_open_id;
                userSelect.appendChild(opt);
            });
            userBadge.classList.add("visible");
        } catch (e) {
            userBadge.textContent = "加载失败";
            userBadge.classList.add("visible", "loading");
        }
    }

    // Toggle badge visibility based on selection
    if (userSelect) {
        userSelect.addEventListener("change", function () {
            if (this.value) {
                userBadge.textContent = "个性化";
                userBadge.classList.add("visible");
                userBadge.classList.remove("loading");
            } else {
                userBadge.classList.remove("visible");
            }
        });
    }

    loadUsers();

    // Focus input on load
    questionInput.focus();
})();
