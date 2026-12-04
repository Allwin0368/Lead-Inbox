(function () {
  "use strict";

  const form = document.getElementById("pin-unlock-form");
  const pinInput = document.getElementById("pin-input");
  const toggleBtn = document.getElementById("toggle-pin-visibility");
  const submitBtn = document.getElementById("unlock-submit");
  const submitLabel = submitBtn ? submitBtn.querySelector(".btn-label") : null;
  const feedback = document.getElementById("unlock-feedback");

  if (!form || !pinInput || !submitBtn || !feedback) {
    return;
  }

  const csrfInput = form.querySelector('input[name="csrf_token"]');
  const apiUrl = form.dataset.apiUrl || "/api/auth/unlock";
  const prefersReducedMotion = window.matchMedia(
    "(prefers-reduced-motion: reduce)"
  ).matches;

  const STATUS_ICONS = {
    error:
      '<svg viewBox="0 0 20 20" fill="currentColor"><path fill-rule="evenodd" d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-.75-11.5a.75.75 0 0 1 1.5 0v4.25a.75.75 0 0 1-1.5 0V6.5Zm.75 8a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z" clip-rule="evenodd"/></svg>',
    success:
      '<svg viewBox="0 0 20 20" fill="currentColor"><path fill-rule="evenodd" d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm3.7-9.3a.75.75 0 0 0-1.06-1.06L9 11.28 7.36 9.64a.75.75 0 0 0-1.06 1.06l2.17 2.17a.75.75 0 0 0 1.06 0l4.17-4.17Z" clip-rule="evenodd"/></svg>',
    info:
      '<svg viewBox="0 0 20 20" fill="currentColor"><path fill-rule="evenodd" d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-.75-9.25a.75.75 0 0 1 1.5 0v4.5a.75.75 0 0 1-1.5 0v-4.5Zm.75-2a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z" clip-rule="evenodd"/></svg>',
    warning:
      '<svg viewBox="0 0 20 20" fill="currentColor"><path fill-rule="evenodd" d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-.75-9.25a.75.75 0 0 1 1.5 0v4.5a.75.75 0 0 1-1.5 0v-4.5Zm.75-2a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z" clip-rule="evenodd"/></svg>',
  };

  function showStatus(kind, message) {
    feedback.className = "status-banner status-banner--" + kind;
    feedback.setAttribute("role", kind === "error" ? "alert" : "status");
    feedback.setAttribute("aria-live", kind === "error" ? "assertive" : "polite");
    feedback.hidden = false;

    const iconEl = feedback.querySelector(".status-banner__icon");
    const textEl = feedback.querySelector(".status-banner__text");
    if (iconEl) {
      iconEl.innerHTML = STATUS_ICONS[kind] || STATUS_ICONS.info;
    }
    if (textEl) {
      textEl.textContent = message;
    }
  }

  function clearErrorState() {
    pinInput.setAttribute("aria-invalid", "false");
    if (feedback.classList.contains("status-banner--error")) {
      feedback.classList.add("is-hidden");
      feedback.hidden = true;
    }
  }

  function setLoading(isLoading) {
    submitBtn.disabled = isLoading;
    submitBtn.setAttribute("aria-busy", isLoading ? "true" : "false");
    submitBtn.classList.toggle("is-loading", isLoading);
    pinInput.readOnly = isLoading;
    if (toggleBtn) {
      toggleBtn.disabled = isLoading;
    }
    if (submitLabel) {
      submitLabel.textContent = isLoading ? "Unlocking…" : "Unlock inbox";
    }
  }

  if (toggleBtn) {
    toggleBtn.addEventListener("click", function () {
      const showing = pinInput.type === "text";
      pinInput.type = showing ? "password" : "text";
      toggleBtn.setAttribute("aria-pressed", showing ? "false" : "true");
      toggleBtn.setAttribute("aria-label", showing ? "Show PIN" : "Hide PIN");
    });
  }

  pinInput.addEventListener("input", function () {
    if (pinInput.getAttribute("aria-invalid") === "true") {
      clearErrorState();
    }
  });

  form.addEventListener("submit", async function (event) {
    event.preventDefault();

    const pin = pinInput.value.trim();
    if (!pin) {
      pinInput.setAttribute("aria-invalid", "true");
      showStatus("error", "Enter your team PIN to unlock the inbox.");
      pinInput.focus();
      return;
    }

    clearErrorState();
    setLoading(true);

    try {
      const response = await fetch(apiUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfInput ? csrfInput.value : "",
        },
        credentials: "same-origin",
        body: JSON.stringify({ pin: pin }),
      });

      let data = {};
      try {
        data = await response.json();
      } catch (_) {
        data = {};
      }

      if (data.csrfToken && csrfInput) {
        csrfInput.value = data.csrfToken;
      }

      if (!response.ok || !data.ok) {
        setLoading(false);
        pinInput.setAttribute("aria-invalid", "true");
        showStatus(
          "error",
          data.message || "Unable to verify PIN right now. Please try again."
        );
        if (response.status === 401) {
          pinInput.value = "";
        }
        pinInput.focus();
        return;
      }

      submitBtn.classList.remove("is-loading");
      submitBtn.setAttribute("aria-busy", "false");
      if (submitLabel) {
        submitLabel.textContent = "Unlocked";
      }
      showStatus("success", data.message || "PIN verified. Opening Lead Inbox…");

      const destination = data.redirectTo || "/inbox";
      if (prefersReducedMotion) {
        window.location.assign(destination);
      } else {
        window.setTimeout(function () {
          window.location.assign(destination);
        }, 200);
      }
    } catch (_) {
      setLoading(false);
      pinInput.setAttribute("aria-invalid", "true");
      showStatus(
        "error",
        "Network error while verifying PIN. Check your connection and try again."
      );
      pinInput.focus();
    }
  });
})();
