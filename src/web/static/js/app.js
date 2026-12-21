(async function () {
  let user;
  try {
    user = await API.get("/api/auth/me");
  } catch (e) {
    window.location.href = "/auth.html";
    return;
  }

  document.getElementById("user-email").textContent = user.email;
  document.getElementById("logout-btn").addEventListener("click", async () => {
    await API.post("/api/auth/logout").catch(() => {});
    window.location.href = "/auth.html";
  });

  const nav = document.getElementById("workspace-nav");
  const navToggle = document.getElementById("nav-toggle");
  function setNavOpen(open) {
    nav.classList.toggle("nav-open", open);
    navToggle.setAttribute("aria-expanded", String(open));
  }
  navToggle.addEventListener("click", () => setNavOpen(!nav.classList.contains("nav-open")));

  const welcome = document.getElementById("empty-state");
  await Sidebar.init((chatId) => {
    setNavOpen(false);
    return Promise.all([Chat.load(chatId), Documents.load(chatId)]);
  });

  const composerInput = document.getElementById("composer-input");
  const sendBtn = document.getElementById("send-btn");
  const titleInput = document.getElementById("chat-title-input");

  welcome.addEventListener("click", async (event) => {
    const action = event.target.closest("button");
    if (!action || action.disabled) return;
    const buttons = welcome.querySelectorAll("button");
    buttons.forEach((button) => { button.disabled = true; });
    try {
      const chatId = Sidebar.getActiveChatId() || await Sidebar.createChat();
      if (Sidebar.getActiveChatId() !== chatId) return;
      if (action.id === "add-pdf-btn") {
        Documents.open();
      } else {
        composerInput.value = action.dataset.prompt;
        composerInput.dispatchEvent(new Event("input"));
        composerInput.focus();
      }
    } catch (error) {
      alert(error.message);
    } finally {
      buttons.forEach((button) => { button.disabled = false; });
    }
  });

  async function sendQuestion() {
    const draft = composerInput.value;
    if (composerInput.disabled || !draft.trim()) return;
    const preview = Documents.getSourceIds();
    if (!preview) {
      alert("Wait for the search sources to load before sending.");
      return;
    }
    if (!Sidebar.getActiveChatId()) {
      composerInput.disabled = sendBtn.disabled = true;
      try {
        const chatId = await Sidebar.createChat();
        if (Sidebar.getActiveChatId() !== chatId) return;
        composerInput.value = draft;
      } catch (error) {
        composerInput.disabled = sendBtn.disabled = false;
        composerInput.value = draft;
        alert(error.message);
        return;
      }
    }
    Chat.send(preview);
  }

  sendBtn.addEventListener("click", sendQuestion);
  composerInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendQuestion();
    }
  });
  composerInput.addEventListener("input", () => {
    composerInput.style.height = "auto";
    composerInput.style.height = Math.min(composerInput.scrollHeight, 200) + "px";
  });

  titleInput.addEventListener("blur", () => Chat.renameCurrentChat(titleInput.value));
  titleInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      titleInput.blur();
    }
  });
})();
