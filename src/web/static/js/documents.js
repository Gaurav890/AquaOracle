const Documents = (function () {
  const drawer = document.getElementById("doc-drawer");
  const listEl = document.getElementById("doc-drawer-list");
  const toggleBtn = document.getElementById("docs-toggle-btn");
  const closeBtn = document.getElementById("doc-drawer-close");
  const uploadZone = document.getElementById("upload-zone");
  const uploadInput = document.getElementById("upload-input");
  const uploadLabel = document.getElementById("upload-label");
  const shareCheckbox = document.getElementById("upload-share-checkbox");

  const summary = document.getElementById("scope-summary");
  const scopeList = document.getElementById("scope-list");
  const jobsEl = document.getElementById("indexing-jobs");
  let currentChatId = null;
  let sourceIds = null;
  let refreshNumber = 0;
  let timer;

  function documentName(doc) {
    return (doc.title || doc.file_name || doc.doc_id).replace(/^[0-9a-f]{32}_/, "");
  }

  function renderScope(scope) {
    sourceIds = scope.documents.map(doc => doc.doc_id);
    const mode = scope.mode === "attached" ? "Attached PDFs" : "Shared library";
    const names = scope.documents.map(documentName);
    summary.textContent = names.length
      ? mode + " · " + names[0] + (names.length > 1 ? " +" + (names.length - 1) : "")
      : mode + " · No searchable PDFs";
    scopeList.replaceChildren();
    for (const doc of scope.documents) {
      const li = document.createElement("li");
      const link = document.createElement("a");
      link.href = "/api/documents/" + encodeURIComponent(doc.doc_id) + "/file";
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = documentName(doc);
      link.title = (doc.file_name || doc.doc_id).replace(/^[0-9a-f]{32}_/, "");
      li.appendChild(link);
      scopeList.appendChild(li);
    }
  }

  function renderJobs(chatId, jobs) {
    jobsEl.replaceChildren();
    for (const job of jobs.filter(job => job.status !== "ready")) {
      const row = document.createElement("div");
      row.className = "index-job";
      row.textContent = job.file_name + " · " + job.stage;
      if (job.status === "failed") {
        const retry = document.createElement("button");
        retry.className = "btn btn-secondary btn-sm";
        retry.textContent = "Retry";
        retry.onclick = async () => {
          retry.disabled = true;
          try {
            await API.post(`/api/chats/${chatId}/indexing-jobs/${job.id}/retry`);
          } catch (error) {
            alert(error.message);
          } finally {
            if (currentChatId === chatId) refresh(chatId);
          }
        };
        row.appendChild(retry);
      }
      jobsEl.appendChild(row);
    }
  }

  function render(docs) {
    listEl.innerHTML = "";
    if (docs.length === 0) {
      listEl.innerHTML = '<div class="doc-drawer-empty">No PDFs attached. This chat searches your shared library and any PDFs imported from the command line.</div>';
      return;
    }
    const scope = document.createElement("p");
    scope.className = "scope-note";
    scope.textContent = "This chat searches only the attached PDFs.";
    listEl.appendChild(scope);
    for (const doc of docs) {
      const item = document.createElement("div");
      item.className = "doc-item";

      const title = document.createElement("div");
      title.className = "doc-item-title";
      title.textContent = documentName(doc);
      item.appendChild(title);

      const meta = document.createElement("div");
      meta.className = "doc-item-meta";
      meta.textContent = `Ready to search · ${doc.page_count} pages`;
      item.appendChild(meta);

      const actions = document.createElement("div");
      actions.className = "doc-item-actions";

      const shareLabel = document.createElement("label");
      const shareInput = document.createElement("input");
      shareInput.type = "checkbox";
      shareInput.checked = doc.is_shared;
      shareInput.addEventListener("change", async () => {
        try {
          await API.post(`/api/documents/${doc.doc_id}/share?share=${shareInput.checked}`);
        } catch (e) {
          shareInput.checked = !shareInput.checked;
          alert(`Couldn't update sharing: ${e.message}`);
        }
      });
      shareLabel.appendChild(shareInput);
      shareLabel.appendChild(document.createTextNode("Shared"));
      actions.appendChild(shareLabel);

      const removeBtn = document.createElement("button");
      removeBtn.className = "doc-item-remove";
      removeBtn.textContent = "Remove from chat";
      removeBtn.style.cursor = "pointer";
      removeBtn.addEventListener("click", async () => {
        await API.del(`/api/chats/${currentChatId}/documents/${doc.doc_id}`);
        refresh(currentChatId);
      });
      actions.appendChild(removeBtn);

      item.appendChild(actions);
      listEl.appendChild(item);
    }
  }

  async function refresh(chatId) {
    const version = ++refreshNumber;
    clearTimeout(timer);
    try {
      const jobs = chatId ? await API.get(`/api/chats/${chatId}/indexing-jobs`) : [];
      const scope = await API.get("/api/document-scope" + (chatId ? "?chat_id=" + encodeURIComponent(chatId) : ""));
      if (version !== refreshNumber) return;
      renderScope(scope);
      const indexing = jobs.filter(job => job.status === "queued" || job.status === "running");
      if (indexing.length) summary.textContent += " · " + indexing.length + " indexing";
      render(scope.mode === "attached" ? scope.documents : []);
      renderJobs(chatId, jobs);
      if (indexing.length) {
        timer = setTimeout(() => refresh(chatId), 1200);
      }
    } catch (error) {
      if (version !== refreshNumber) return;
      sourceIds = null;
      scopeList.replaceChildren();
      summary.textContent = "Could not load search sources. Retrying…";
      timer = setTimeout(() => refresh(chatId), 3000);
    }
  }

  function load(chatId) {
    currentChatId = chatId;
    sourceIds = null;
    jobsEl.replaceChildren();
    listEl.replaceChildren();
    scopeList.replaceChildren();
    summary.textContent = "Loading search sources…";
    toggleBtn.disabled = !chatId;
    uploadLabel.textContent = "Drop a PDF here or click to upload";
    if (!chatId) close();
    return refresh(chatId);
  }

  async function uploadFile(file) {
    const chatId = currentChatId;
    if (!chatId || !file) return;
    uploadLabel.textContent = "Uploading " + file.name + "…";
    try {
      await API.uploadFile(`/api/chats/${chatId}/indexing-jobs?share=${shareCheckbox.checked}`, file);
      if (chatId !== currentChatId) return;
      uploadLabel.textContent = "Drop a PDF here or click to upload";
      await refresh(chatId);
    } catch (error) {
      if (chatId === currentChatId) uploadLabel.textContent = "Upload failed: " + error.message;
    } finally {
      uploadInput.value = "";
    }
  }

  function open() {
    if (!currentChatId) return;
    drawer.classList.add("open");
    toggleBtn.setAttribute("aria-expanded", "true");
    closeBtn.focus();
  }
  function close() {
    drawer.classList.remove("open");
    toggleBtn.setAttribute("aria-expanded", "false");
    if (drawer.contains(document.activeElement)) toggleBtn.focus();
  }
  toggleBtn.addEventListener("click", () => drawer.classList.contains("open") ? close() : open());
  closeBtn.addEventListener("click", close);
  drawer.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });

  uploadInput.addEventListener("change", () => uploadFile(uploadInput.files[0]));
  uploadZone.addEventListener("dragover", (e) => e.preventDefault());
  uploadZone.addEventListener("drop", (e) => {
    e.preventDefault();
    const file = e.dataTransfer.files[0];
    if (file) uploadFile(file);
  });

  window.addEventListener("focus", () => refresh(currentChatId));
  return { load, open, getSourceIds: () => sourceIds };
})();
