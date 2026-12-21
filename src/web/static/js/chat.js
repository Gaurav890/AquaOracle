const Chat = (function () {
  let currentChatId = null;
  const pendingChats = new Set();

  const messagesEl = document.getElementById("messages");
  const emptyStateEl = document.getElementById("empty-state");
  const titleInput = document.getElementById("chat-title-input");
  const providerBadge = document.getElementById("provider-badge");
  const composerInput = document.getElementById("composer-input");
  const sendBtn = document.getElementById("send-btn");

  function setComposerEnabled(enabled) {
    composerInput.disabled = !enabled;
    sendBtn.disabled = !enabled;
    titleInput.disabled = !enabled || !currentChatId;
  }

  function formatPageAndLines(pageNumbers, lineRanges) {
    if (!pageNumbers || pageNumbers.length === 0) return "";
    if (!lineRanges || Object.keys(lineRanges).length === 0) {
      return pageNumbers.length === 1
        ? `p.${pageNumbers[0]}`
        : `p.${pageNumbers[0]}-${pageNumbers[pageNumbers.length - 1]}`;
    }
    return pageNumbers
      .map((page) => {
        const range = lineRanges[page] ?? lineRanges[String(page)];
        if (!range) return `p.${page}`;
        const [start, end] = range;
        return start === end ? `p.${page} L${start}` : `p.${page} L${start}-${end}`;
      })
      .join("; ");
  }

  function renderSources(sources) {
    if (!sources || sources.length === 0) return null;
    const wrap = document.createElement("div");
    wrap.className = "message-sources";
    for (const s of sources) {
      const chip = document.createElement("a");
      chip.className = "source-chip";
      const locator = formatPageAndLines(s.page_numbers, s.line_ranges);
      // Web uploads carry a unique storage prefix. Keep the original ID in the PDF link.
      const name = s.doc_id.replace(/^[0-9a-f]{32}_/, "").replace(/_/g, " ");
      chip.textContent = `[${s.index}] ${name}${locator ? " · " + locator : ""}`;
      chip.title = s.section || name;

      const firstPage = s.page_numbers && s.page_numbers.length ? s.page_numbers[0] : null;
      chip.href = `/api/documents/${encodeURIComponent(s.doc_id)}/file${firstPage ? `#page=${firstPage}` : ""}`;
      chip.target = "_blank";
      chip.rel = "noopener";

      wrap.appendChild(chip);
    }
    return wrap;
  }

  function typingIndicator() {
    const wrap = document.createElement("span");
    wrap.className = "typing-indicator";
    wrap.innerHTML = '<span class="dot"></span><span class="dot"></span><span class="dot"></span>';
    return wrap;
  }

  function renderFeedbackControls(messageId, currentRating) {
    const wrap = document.createElement("div");
    wrap.className = "feedback-controls";

    function makeButton(rating, glyph) {
      const btn = document.createElement("button");
      btn.className = "feedback-btn" + (currentRating === rating ? " active" : "");
      btn.textContent = glyph;
      btn.title = rating === "up" ? "Good answer" : "Bad answer";
      btn.addEventListener("click", async () => {
        try {
          await API.post(`/api/messages/${messageId}/feedback`, { rating });
          wrap.querySelectorAll(".feedback-btn").forEach((b) => b.classList.remove("active"));
          btn.classList.add("active");
        } catch (e) {
          // No QueryLog row (e.g. a message from before this feature shipped) — nothing to rate.
        }
      });
      return btn;
    }

    wrap.appendChild(makeButton("up", "\u{1F44D}"));
    wrap.appendChild(makeButton("down", "\u{1F44E}"));
    return wrap;
  }

  function appendMessage({ role, content, sources, isError, pending, messageId, userFeedback }) {
    const msgEl = document.createElement("div");
    msgEl.className = `message message-${role}` + (isError ? " message-error" : "");

    const bubble = document.createElement("div");
    bubble.className = "message-bubble";
    if (pending) {
      bubble.appendChild(typingIndicator());
    } else {
      bubble.textContent = content;
    }
    msgEl.appendChild(bubble);

    const sourcesEl = renderSources(sources);
    if (sourcesEl) msgEl.appendChild(sourcesEl);

    if (role === "assistant" && !isError && messageId) {
      msgEl.appendChild(renderFeedbackControls(messageId, userFeedback));
    }

    messagesEl.querySelector(".messages-inner")?.appendChild(msgEl) || messagesEl.appendChild(msgEl);
    messagesEl.scrollTop = messagesEl.scrollHeight;
    return bubble;
  }

  function clearMessages() {
    messagesEl.innerHTML = '<div class="messages-inner"></div>';
  }

  async function load(chatId) {
    setComposerEnabled(false);
    providerBadge.disabled = true;
    composerInput.value = "";
    composerInput.style.height = "auto";
    if (!chatId) {
      currentChatId = null;
      clearMessages();
      messagesEl.appendChild(emptyStateEl);
      providerBadge.textContent = "Ollama";
      titleInput.value = "";
      setComposerEnabled(true);
      return;
    }

    currentChatId = chatId;
    clearMessages();
    const [chat, messages] = await Promise.all([
      API.get(`/api/chats/${chatId}`),
      API.get(`/api/chats/${chatId}/messages`),
    ]);

    if (currentChatId !== chatId) return;
    providerBadge.disabled = false;
    titleInput.value = chat.title;
    providerBadge.textContent = `${chat.provider.toUpperCase()}${chat.model ? " · " + chat.model : ""}`;
    clearMessages();
    if (!messages.length) messagesEl.appendChild(emptyStateEl);
    for (const m of messages) {
      appendMessage({
        role: m.role,
        content: m.content,
        sources: m.sources,
        isError: m.content.startsWith("Error:"),
        messageId: m.id,
        userFeedback: m.user_feedback,
      });
    }
    setComposerEnabled(!pendingChats.has(chatId));
  }

  function send(sourceIds) {
    const text = composerInput.value.trim();
    const chatId = currentChatId;
    if (!text || !chatId || composerInput.disabled || pendingChats.has(chatId)) return;
    pendingChats.add(chatId);
    emptyStateEl.remove();

    composerInput.value = "";
    composerInput.style.height = "auto";
    setComposerEnabled(false);

    appendMessage({ role: "user", content: text });
    const assistantBubble = appendMessage({ role: "assistant", content: "", pending: true });
    let accumulated = "";

    function finish() {
      pendingChats.delete(chatId);
      if (currentChatId !== chatId) return;
      if (!assistantBubble.isConnected) {
        load(chatId);
        return;
      }
      setComposerEnabled(true);
    }

    API.streamPost(
      `/api/chats/${chatId}/messages`,
      { message: text, source_ids: sourceIds },
      (eventName, data) => {
        if (eventName === "token") {
          accumulated += data.text;
          assistantBubble.textContent = accumulated;
          if (assistantBubble.isConnected) messagesEl.scrollTop = messagesEl.scrollHeight;
        } else if (eventName === "done") {
          assistantBubble.textContent = data.answer;
          const sourcesEl = renderSources(data.sources);
          if (sourcesEl) assistantBubble.parentElement.appendChild(sourcesEl);
          if (data.message_id) {
            assistantBubble.parentElement.appendChild(renderFeedbackControls(data.message_id, null));
          }
          finish();
          API.get(`/api/chats/${chatId}`).then((chat) => {
            if (currentChatId === chatId) titleInput.value = chat.title;
            Sidebar.touchChat(chatId, { title: chat.title, updated_at: chat.updated_at });
          });
        } else if (eventName === "error") {
          assistantBubble.parentElement.classList.add("message-error");
          assistantBubble.textContent = `Error: ${data.message}`;
          finish();
        }
      },
      async (err) => {
        if (err.status === 409) {
          pendingChats.delete(chatId);
          if (currentChatId !== chatId) return;
          await Promise.all([load(chatId), Documents.load(chatId)]);
          if (currentChatId === chatId) {
            composerInput.value = text;
            composerInput.focus();
            alert(err.message);
          }
          return;
        }
        assistantBubble.parentElement.classList.add("message-error");
        assistantBubble.textContent = `Error: ${err.message}`;
        finish();
      }
    );
  }

  async function renameCurrentChat(title) {
    if (!currentChatId || !title.trim()) return;
    const chatId = currentChatId;
    const chat = await API.patch(`/api/chats/${chatId}`, { title: title.trim() });
    Sidebar.touchChat(chatId, { title: chat.title });
  }

  return { load, send, renameCurrentChat, getCurrentChatId: () => currentChatId };
})();
