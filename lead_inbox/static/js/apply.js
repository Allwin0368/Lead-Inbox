(function () {
  "use strict";

  const form = document.getElementById("lead-apply-form");
  const formContainer = document.getElementById("lead-form-container");
  const confirmationPanel = document.getElementById("lead-confirmation");
  const confirmationTitle = document.getElementById("confirmation-title");
  const confirmationMessage = document.getElementById("confirmation-message");
  const confirmationReference = document.getElementById("confirmation-reference");
  const feedback = document.getElementById("apply-feedback");
  const submitBtn = document.getElementById("lead-submit");
  const submitLabel = submitBtn ? submitBtn.querySelector(".btn-label") : null;

  if (!form || !feedback || !submitBtn) {
    return;
  }

  const csrfInput = form.querySelector('input[name="csrf_token"]');
  const apiUrl = form.dataset.apiUrl || "/api/leads";

  const FIELDS = {
    name: document.getElementById("lead-name"),
    phone: document.getElementById("lead-phone"),
    email: document.getElementById("lead-email"),
    company: document.getElementById("lead-company"),
    industry: document.getElementById("lead-industry"),
    monthly_revenue: document.getElementById("lead-revenue"),
    goals: document.getElementById("lead-goals"),
  };

  const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
  const PHONE_ALLOWED_RE = /^[0-9+\-().\s]+$/;

  const STATUS_ICONS = {
    error:
      '<svg viewBox="0 0 20 20" fill="currentColor"><path fill-rule="evenodd" d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-.75-11.5a.75.75 0 0 1 1.5 0v4.25a.75.75 0 0 1-1.5 0V6.5Zm.75 8a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z" clip-rule="evenodd"/></svg>',
    info:
      '<svg viewBox="0 0 20 20" fill="currentColor"><path fill-rule="evenodd" d="M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16Zm-.75-9.25a.75.75 0 0 1 1.5 0v4.5a.75.75 0 0 1-1.5 0v-4.5Zm.75-2a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z" clip-rule="evenodd"/></svg>',
  };

  function showBanner(kind, message) {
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

  function hideBanner() {
    feedback.classList.add("is-hidden");
    feedback.hidden = true;
  }

  function setFieldError(key, message) {
    const input = FIELDS[key];
    const errorEl = document.getElementById("error-" + key);
    if (!input || !errorEl) {
      return;
    }

    if (message) {
      input.setAttribute("aria-invalid", "true");
      errorEl.textContent = message;
      errorEl.classList.remove("is-hidden");
    } else {
      input.setAttribute("aria-invalid", "false");
      errorEl.textContent = "";
      errorEl.classList.add("is-hidden");
    }
  }

  function validateField(key) {
    const input = FIELDS[key];
    if (!input) {
      return "";
    }
    const value = input.value.trim();

    switch (key) {
      case "name":
        if (!value) return "Enter your full name.";
        if (value.length > 120) return "Name must be 120 characters or fewer.";
        return "";

      case "phone": {
        if (!value) return "Enter a phone number so our team can reach you.";
        if (value.length > 32 || !PHONE_ALLOWED_RE.test(value)) {
          return "Enter a valid phone number (digits, spaces, +, -, or parentheses).";
        }
        const digits = value.replace(/\D/g, "");
        if (digits.length < 7 || digits.length > 15) {
          return "Enter a valid phone number with 7 to 15 digits (for example, +1 555 234 5678).";
        }
        return "";
      }

      case "email":
        if (!value) return "Enter your work email address.";
        if (value.length > 254 || !EMAIL_RE.test(value)) {
          return "Enter a valid email address (for example, alex@company.com).";
        }
        return "";

      case "company":
        if (!value) return "Enter your company name.";
        if (value.length > 150) return "Company name must be 150 characters or fewer.";
        return "";

      case "industry":
        if (!value) return "Select your industry.";
        return "";

      case "monthly_revenue":
        if (!value) return "Select your approximate monthly revenue.";
        return "";

      case "goals":
        if (!value) return "Tell us briefly what you are looking to achieve.";
        if (value.length > 2000) {
          return "Please keep your message within 2,000 characters.";
        }
        return "";

      default:
        return "";
    }
  }

  function validateForm() {
    const errors = {};
    let firstInvalidKey = null;

    Object.keys(FIELDS).forEach(function (key) {
      const errorMsg = validateField(key);
      setFieldError(key, errorMsg);
      if (errorMsg) {
        errors[key] = errorMsg;
        if (!firstInvalidKey) {
          firstInvalidKey = key;
        }
      }
    });

    return { errors, firstInvalidKey };
  }

  function setLoading(isLoading) {
    submitBtn.disabled = isLoading;
    submitBtn.setAttribute("aria-busy", isLoading ? "true" : "false");
    submitBtn.classList.toggle("is-loading", isLoading);
    if (submitLabel) {
      submitLabel.textContent = isLoading ? "Submitting…" : "Submit inquiry";
    }
  }

  Object.keys(FIELDS).forEach(function (key) {
    const input = FIELDS[key];
    if (!input) {
      return;
    }
    const eventName = input.tagName === "SELECT" ? "change" : "input";
    input.addEventListener(eventName, function () {
      if (input.getAttribute("aria-invalid") === "true") {
        setFieldError(key, validateField(key));
      }
    });
  });

  form.addEventListener("submit", async function (event) {
    event.preventDefault();

    const validation = validateForm();
    if (validation.firstInvalidKey) {
      showBanner("error", "Please check the highlighted fields and try again.");
      const firstField = FIELDS[validation.firstInvalidKey];
      if (firstField) {
        firstField.focus();
      }
      return;
    }

    hideBanner();
    setLoading(true);

    const payload = {};
    Object.keys(FIELDS).forEach(function (key) {
      payload[key] = FIELDS[key] ? FIELDS[key].value.trim() : "";
    });

    try {
      const response = await fetch(apiUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfInput ? csrfInput.value : "",
        },
        credentials: "same-origin",
        body: JSON.stringify(payload),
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

        if (data.errors && typeof data.errors === "object") {
          let firstServerErrorKey = null;
          Object.keys(FIELDS).forEach(function (key) {
            const msg = data.errors[key] || "";
            setFieldError(key, msg);
            if (msg && !firstServerErrorKey) {
              firstServerErrorKey = key;
            }
          });
          if (firstServerErrorKey && FIELDS[firstServerErrorKey]) {
            FIELDS[firstServerErrorKey].focus();
          }
        }

        showBanner(
          "error",
          data.message ||
            "We couldn't save your inquiry right now. Your details are still filled in—please try again."
        );
        return;
      }

      // Only reveal confirmation after the server confirms persistence (201 / ok: true).
      setLoading(false);
      if (confirmationTitle) {
        confirmationTitle.textContent = "Inquiry received";
      }
      if (confirmationMessage && data.message) {
        confirmationMessage.textContent = data.message;
      }
      if (confirmationReference && data.lead && data.lead.reference) {
        confirmationReference.innerHTML =
          "Reference: <strong>" +
          String(data.lead.reference).replace(/[<>&"']/g, "") +
          "</strong>";
      }
      if (formContainer) {
        formContainer.classList.add("is-hidden");
        formContainer.hidden = true;
      }
      if (confirmationPanel) {
        confirmationPanel.classList.remove("is-hidden");
        confirmationPanel.hidden = false;
        confirmationPanel.focus();
      }
    } catch (_) {
      setLoading(false);
      showBanner(
        "error",
        "Network error while sending your inquiry. Your details are still filled in—please try again."
      );
    }
  });
})();
