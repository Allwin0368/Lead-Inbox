(function () {
  "use strict";

  const root = document.getElementById("inbox-root");
  const leadsList = document.getElementById("leads-list");
  const emptyState = document.getElementById("leads-empty-state");
  const countBadge = document.getElementById("lead-count-badge");
  const refreshBtn = document.getElementById("refresh-leads-btn");
  const liveStatusText = document.getElementById("live-status-text");
  const lastUpdatedText = document.getElementById("last-updated-text");
  const liveBanner = document.getElementById("inbox-live-banner");
  const searchInput = document.getElementById("inbox-search");
  const statusFilter = document.getElementById("filter-status");
  const scoreFilter = document.getElementById("filter-score");
  const sortSelect = document.getElementById("sort-leads");
  const clearFiltersBtn = document.getElementById("clear-filters-btn");
  const filterEmptyState = document.getElementById("leads-filter-empty");
  const resetFiltersEmptyBtn = document.getElementById("reset-filters-empty-btn");

  const FOLLOWUP_STATUSES = [
    "New",
    "Contacted",
    "Meeting Scheduled",
    "Not Relevant",
  ];
  let allLeads = [];
  let lastLeadsSignature = "";
  const expandedLeadIds = new Set();

  if (!root || !leadsList) {
    return;
  }

  const apiLeadsUrl = root.dataset.apiLeadsUrl || "/api/inbox/leads";
  let csrfToken = root.dataset.csrfToken || "";
  const POLL_INTERVAL_MS = 4000;
  let pollTimer = null;
  let isFetching = false;
  let knownIds = new Set(
    Array.from(leadsList.querySelectorAll("[data-lead-id]")).map(function (el) {
      return el.getAttribute("data-lead-id");
    })
  );

  function showLiveBanner(kind, message) {
    if (!liveBanner) {
      return;
    }
    liveBanner.className = "status-banner status-banner--" + kind;
    liveBanner.setAttribute("role", kind === "error" ? "alert" : "status");
    liveBanner.hidden = false;
    const textEl = liveBanner.querySelector(".status-banner__text");
    if (textEl) {
      textEl.textContent = message;
    }
  }

  function hideLiveBanner() {
    if (!liveBanner) {
      return;
    }
    liveBanner.classList.add("is-hidden");
    liveBanner.hidden = true;
  }

  function formatTimestamp(isoString) {
    if (!isoString) {
      return "";
    }
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) {
      return isoString;
    }
    return parsed.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function formatElapsed(isoString) {
    if (!isoString) {
      return "";
    }
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) {
      return "";
    }
    const diffMs = Math.max(0, Date.now() - parsed.getTime());
    const mins = Math.floor(diffMs / 60000);
    if (mins < 1) return "Just now";
    if (mins < 60) return mins + "m elapsed";
    const hours = Math.floor(mins / 60);
    const remMins = mins % 60;
    if (hours < 24) {
      return hours + "h " + remMins + "m elapsed";
    }
    const days = Math.floor(hours / 24);
    return days + "d elapsed";
  }

  function createEl(tag, className, text) {
    const el = document.createElement(tag);
    if (className) {
      el.className = className;
    }
    if (text !== undefined && text !== null) {
      el.textContent = String(text);
    }
    return el;
  }

  function formatTelHref(phone) {
    if (typeof phone !== "string") {
      return "";
    }
    const stripped = phone.trim();
    if (!stripped) {
      return "";
    }
    const hasPlus = stripped.startsWith("+");
    const digits = stripped.replace(/\D/g, "");
    if (digits.length < 7 || digits.length > 15) {
      return "";
    }
    return "tel:" + (hasPlus ? "+" : "") + digits;
  }

  function buildMetaItem(label, value, hrefValue) {
    const item = createEl("div", "lead-meta-item");
    item.appendChild(createEl("dt", "", label));
    const dd = createEl("dd");
    if (hrefValue && value) {
      const link = createEl("a", "", value);
      link.href = hrefValue;
      dd.appendChild(link);
    } else {
      dd.textContent = value || "";
    }
    item.appendChild(dd);
    return item;
  }

  function buildLeadCard(lead, isNewArrival) {
    const isExpanded = expandedLeadIds.has(lead.id);
    const card = createEl(
      "article",
      "lead-card lead-card--compact" + (isNewArrival ? " lead-card--arrived" : "")
    );
    card.setAttribute("data-lead-id", lead.id);

    const compactRow = createEl("div", "lead-compact-row");
    const compactMain = createEl("div", "lead-compact-row__main");
    compactMain.appendChild(createEl("h2", "lead-card__name", lead.name));

    const aiStatus = lead.ai_status || (lead.ai_category ? "scored" : "pending");
    if (aiStatus === "scored" && lead.ai_category) {
      compactMain.appendChild(
        createEl(
          "span",
          "ai-pill ai-pill--" + String(lead.ai_category).toLowerCase(),
          lead.ai_category
        )
      );
    } else if (aiStatus === "failed") {
      compactMain.appendChild(
        createEl("span", "ai-pill ai-pill--failed", "Score unavailable")
      );
    } else {
      compactMain.appendChild(
        createEl("span", "ai-pill ai-pill--pending", "Scoring…")
      );
    }
    compactRow.appendChild(compactMain);

    const compactActions = createEl("div", "lead-compact-row__actions");
    const detailsBtn = createEl(
      "button",
      "btn btn-secondary btn-sm details-toggle-btn",
      isExpanded ? "Hide details" : "Details"
    );
    detailsBtn.type = "button";
    detailsBtn.setAttribute("data-lead-id", lead.id);
    detailsBtn.setAttribute("aria-expanded", isExpanded ? "true" : "false");
    detailsBtn.setAttribute("aria-controls", "details-" + lead.id);
    detailsBtn.setAttribute(
      "aria-label",
      (isExpanded ? "Hide details for " : "Show details for ") + (lead.name || "lead")
    );
    compactActions.appendChild(detailsBtn);

    const deleteBtn = createEl(
      "button",
      "btn btn-danger btn-sm delete-lead-btn",
      "Delete"
    );
    deleteBtn.type = "button";
    deleteBtn.setAttribute("data-delete-id", lead.id);
    deleteBtn.setAttribute("data-lead-name", lead.name || "this lead");
    deleteBtn.setAttribute("aria-label", "Delete " + (lead.name || "lead"));
    compactActions.appendChild(deleteBtn);

    compactRow.appendChild(compactActions);
    card.appendChild(compactRow);

    const detailsPanel = createEl(
      "div",
      "lead-details-panel" + (isExpanded ? "" : " is-hidden")
    );
    detailsPanel.id = "details-" + lead.id;
    detailsPanel.hidden = !isExpanded;

    const header = createEl("div", "lead-details-header");
    const identity = createEl("div", "lead-card__identity");
    const titleRow = createEl("div", "lead-card__title-row");
    titleRow.appendChild(createEl("span", "lead-card__name", lead.name));
    titleRow.appendChild(createEl("span", "lead-card__ref", lead.reference));
    identity.appendChild(titleRow);
    identity.appendChild(createEl("p", "lead-card__company", lead.company));
    header.appendChild(identity);

    const badges = createEl("div", "lead-card__badges");
    badges.appendChild(createEl("span", "status-pill status-pill--new", lead.status || "New"));

    const notifyStatus = lead.notification_status || "pending";
    const notifyText =
      notifyStatus === "sent"
        ? "Email sent"
        : notifyStatus === "failed"
          ? "Email failed"
          : "Email pending";
    badges.appendChild(
      createEl("span", "notify-pill notify-pill--" + notifyStatus, notifyText)
    );

    const timeLabel = formatTimestamp(lead.created_at);
    const elapsedLabel = formatElapsed(lead.created_at);
    const timeEl = createEl(
      "time",
      "lead-card__time",
      elapsedLabel ? timeLabel + " · " + elapsedLabel : timeLabel
    );
    timeEl.dateTime = lead.created_at || "";
    badges.appendChild(timeEl);
    header.appendChild(badges);
    detailsPanel.appendChild(header);

    const telHref = lead.tel_href || formatTelHref(lead.phone || "");
    const grid = createEl("dl", "lead-meta-grid");
    grid.appendChild(
      buildMetaItem("Email", lead.email, lead.email ? "mailto:" + lead.email : "")
    );
    grid.appendChild(buildMetaItem("Phone", lead.phone || "Not provided", telHref));
    grid.appendChild(buildMetaItem("Industry", lead.industry));
    grid.appendChild(buildMetaItem("Monthly Revenue", lead.monthly_revenue));
    detailsPanel.appendChild(grid);

    const goals = createEl("div", "lead-goals");
    goals.appendChild(createEl("div", "lead-goals__label", "What are you looking to achieve?"));
    goals.appendChild(createEl("p", "lead-goals__body", lead.goals));
    detailsPanel.appendChild(goals);

    if (aiStatus === "scored" && lead.ai_explanation) {
      const aiBox = createEl("div", "lead-ai-box");
      aiBox.appendChild(
        createEl(
          "span",
          "ai-pill ai-pill--" + String(lead.ai_category || "warm").toLowerCase(),
          lead.ai_category || "Scored"
        )
      );
      aiBox.appendChild(createEl("p", "lead-ai-text", lead.ai_explanation));
      detailsPanel.appendChild(aiBox);
    } else {
      const aiBox = createEl("div", "lead-ai-box lead-ai-box--action");
      aiBox.setAttribute("role", "status");
      const textWrap = createEl("div", "lead-ai-status-text");
      if (aiStatus === "failed") {
        textWrap.appendChild(createEl("strong", "", "AI scoring failed: "));
        textWrap.appendChild(
          createEl("span", "", lead.ai_error || "Unable to score this lead right now.")
        );
      } else {
        textWrap.appendChild(createEl("strong", "", "AI scoring pending: "));
        textWrap.appendChild(
          createEl("span", "", "Run scoring to classify this lead as Hot, Warm, or Cold.")
        );
      }
      aiBox.appendChild(textWrap);

      const scoreBtn = createEl(
        "button",
        "btn btn-secondary btn-sm retry-score-btn",
        aiStatus === "failed" ? "Retry scoring" : "Score now"
      );
      scoreBtn.type = "button";
      scoreBtn.setAttribute("data-score-id", lead.id);
      aiBox.appendChild(scoreBtn);
      detailsPanel.appendChild(aiBox);
    }

    // Sales follow-up actions: Call button + separate follow-up status selector
    const actionsRow = createEl("div", "lead-card__actions");
    const phoneIconSvg =
      '<svg class="btn-icon" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true"><path d="M2 3.5A1.5 1.5 0 0 1 3.5 2h1.148a1.5 1.5 0 0 1 1.465 1.175l.716 3.223a1.5 1.5 0 0 1-1.052 1.767l-.933.267c-.41.117-.643.555-.48.95a11.542 11.542 0 0 0 6.254 6.254c.395.163.833-.07.95-.48l.267-.933a1.5 1.5 0 0 1 1.767-1.052l3.223.716A1.5 1.5 0 0 1 18 15.352V16.5a1.5 1.5 0 0 1-1.5 1.5H15c-1.149 0-2.263-.15-3.326-.43A13.022 13.022 0 0 1 2.43 8.326 13.019 13.019 0 0 1 2 5V3.5Z"/></svg>';
    if (telHref) {
      const callLink = createEl("a", "btn btn-primary btn-sm call-btn");
      callLink.href = telHref;
      callLink.setAttribute(
        "aria-label",
        "Call " + (lead.name || "lead") + " at " + (lead.phone || "")
      );
      callLink.innerHTML = phoneIconSvg;
      callLink.appendChild(createEl("span", "", "Call"));
      actionsRow.appendChild(callLink);
    } else {
      const disabledCallBtn = createEl("button", "btn btn-primary btn-sm call-btn");
      disabledCallBtn.type = "button";
      disabledCallBtn.disabled = true;
      disabledCallBtn.setAttribute("aria-disabled", "true");
      disabledCallBtn.setAttribute(
        "aria-label",
        "Call unavailable: no valid phone number"
      );
      disabledCallBtn.title = "No valid phone number available";
      disabledCallBtn.innerHTML = phoneIconSvg;
      disabledCallBtn.appendChild(createEl("span", "", "Call unavailable"));
      actionsRow.appendChild(disabledCallBtn);
    }

    const statusWrap = createEl("div", "lead-status-control");
    const statusLabel = createEl("label", "lead-status-control__label", "Follow-up");
    statusLabel.htmlFor = "status-" + lead.id;
    statusWrap.appendChild(statusLabel);

    const statusSelect = createEl(
      "select",
      "form-control form-select form-control--sm followup-status-select"
    );
    statusSelect.id = "status-" + lead.id;
    statusSelect.setAttribute("data-lead-id", lead.id);
    statusSelect.setAttribute("data-prev-status", lead.status || "New");
    statusSelect.setAttribute("aria-label", "Follow-up status for " + (lead.name || "lead"));
    FOLLOWUP_STATUSES.forEach(function (opt) {
      const optionEl = document.createElement("option");
      optionEl.value = opt;
      optionEl.textContent = opt;
      if ((lead.status || "New") === opt) {
        optionEl.selected = true;
      }
      statusSelect.appendChild(optionEl);
    });
    statusWrap.appendChild(statusSelect);
    statusWrap.appendChild(createEl("span", "followup-save-state", ""));
    actionsRow.appendChild(statusWrap);

    detailsPanel.appendChild(actionsRow);

    if (notifyStatus === "failed") {
      const alertBox = createEl("div", "lead-notify-alert");
      alertBox.setAttribute("role", "status");

      const textWrap = createEl("div", "lead-notify-alert__text");
      textWrap.appendChild(createEl("strong", "", "Notification failed: "));
      textWrap.appendChild(
        createEl(
          "span",
          "",
          lead.notification_error || "Unable to deliver email alert."
        )
      );
      alertBox.appendChild(textWrap);

      const retryBtn = createEl(
        "button",
        "btn btn-secondary btn-sm retry-notify-btn",
        "Retry email"
      );
      retryBtn.type = "button";
      retryBtn.setAttribute("data-retry-id", lead.id);
      alertBox.appendChild(retryBtn);
      detailsPanel.appendChild(alertBox);
    }

    card.appendChild(detailsPanel);
    return card;
  }

  function getFilteredLeads(leads) {
    const query = searchInput ? searchInput.value.trim().toLowerCase() : "";
    const statusVal = statusFilter ? statusFilter.value : "";
    const scoreVal = scoreFilter ? scoreFilter.value : "";
    const sortVal = sortSelect ? sortSelect.value : "newest";

    const hasFilters = Boolean(query || statusVal || scoreVal || (sortVal && sortVal !== "newest"));
    if (clearFiltersBtn) {
      clearFiltersBtn.classList.toggle("is-hidden", !hasFilters);
      clearFiltersBtn.hidden = !hasFilters;
    }

    const filtered = leads.filter(function (lead) {
      const leadStatus = lead.follow_up_status || lead.status || "New";
      if (statusVal && leadStatus !== statusVal) {
        return false;
      }
      if (scoreVal) {
        const aiStatus = lead.ai_status || (lead.ai_category ? "scored" : "pending");
        if (scoreVal === "incomplete") {
          if (aiStatus === "scored" && lead.ai_category) {
            return false;
          }
        } else if (lead.ai_category !== scoreVal) {
          return false;
        }
      }
      if (query) {
        const haystack = [
          lead.name,
          lead.company,
          lead.email,
          lead.phone,
          lead.industry,
          lead.goals,
        ]
          .join(" ")
          .toLowerCase();
        if (!haystack.includes(query)) {
          return false;
        }
      }
      return true;
    });

    if (sortVal === "followup") {
      const statusRank = {
        New: 0,
        Contacted: 1,
        "Meeting Scheduled": 2,
        "Not Relevant": 3,
      };
      return filtered.slice().sort(function (a, b) {
        const ra = statusRank[a.follow_up_status || a.status || "New"] ?? 99;
        const rb = statusRank[b.follow_up_status || b.status || "New"] ?? 99;
        if (ra !== rb) return ra - rb;
        return String(b.created_at || "").localeCompare(String(a.created_at || ""));
      });
    }

    if (sortVal === "score") {
      const scoreRank = { Hot: 0, Warm: 1, Cold: 2 };
      return filtered.slice().sort(function (a, b) {
        const ra = scoreRank[a.ai_category] ?? 99;
        const rb = scoreRank[b.ai_category] ?? 99;
        if (ra !== rb) return ra - rb;
        return String(b.created_at || "").localeCompare(String(a.created_at || ""));
      });
    }

    return filtered;
  }

  function renderLeads(leads) {
    allLeads = leads;
    const filtered = getFilteredLeads(leads);
    const totalCount = leads.length;
    const shownCount = filtered.length;

    if (countBadge) {
      countBadge.textContent =
        shownCount === totalCount
          ? totalCount + (totalCount === 1 ? " lead" : " leads")
          : shownCount + " of " + totalCount;
    }

    if (emptyState) {
      const showEmpty = totalCount === 0;
      emptyState.classList.toggle("is-hidden", !showEmpty);
      emptyState.hidden = !showEmpty;
    }

    if (filterEmptyState) {
      const showFilterEmpty = totalCount > 0 && shownCount === 0;
      filterEmptyState.classList.toggle("is-hidden", !showFilterEmpty);
      filterEmptyState.hidden = !showFilterEmpty;
    }

    const fragment = document.createDocumentFragment();
    const nextIds = new Set();

    leads.forEach(function (lead) {
      nextIds.add(lead.id);
    });
    filtered.forEach(function (lead) {
      const isNew = knownIds.size > 0 && !knownIds.has(lead.id);
      fragment.appendChild(buildLeadCard(lead, isNew));
    });

    leadsList.innerHTML = "";
    leadsList.appendChild(fragment);
    knownIds = nextIds;
  }

  async function fetchLeads(manual) {
    if (isFetching) {
      return;
    }
    isFetching = true;
    if (manual && refreshBtn) {
      refreshBtn.disabled = true;
      refreshBtn.textContent = "Refreshing…";
    }

    try {
      const response = await fetch(apiLeadsUrl, {
        method: "GET",
        headers: { Accept: "application/json" },
        credentials: "same-origin",
      });

      if (response.status === 401) {
        window.location.assign("/");
        return;
      }

      const data = await response.json();
      if (!response.ok || !data.ok) {
        if (liveStatusText) {
          liveStatusText.textContent = "Sync paused";
        }
        if (manual) {
          showLiveBanner(
            "warning",
            data.message || "Unable to refresh leads right now."
          );
        }
        return;
      }

      hideLiveBanner();
      const incomingLeads = Array.isArray(data.leads) ? data.leads : [];
      const nextSignature = JSON.stringify(incomingLeads);
      const activeEl = document.activeElement;
      const isEditingStatus =
        !manual &&
        activeEl &&
        activeEl.classList &&
        activeEl.classList.contains("followup-status-select");

      if (!isEditingStatus && (manual || nextSignature !== lastLeadsSignature)) {
        lastLeadsSignature = nextSignature;
        renderLeads(incomingLeads);
      } else {
        allLeads = incomingLeads;
      }
      if (liveStatusText) {
        liveStatusText.textContent = "Live";
      }
      if (lastUpdatedText) {
        lastUpdatedText.textContent =
          "Updated " + formatTimestamp(data.fetchedAt || new Date().toISOString());
      }
    } catch (_) {
      if (liveStatusText) {
        liveStatusText.textContent = "Reconnecting…";
      }
    } finally {
      isFetching = false;
      if (manual && refreshBtn) {
        refreshBtn.disabled = false;
        refreshBtn.textContent = "Refresh";
      }
    }
  }

  async function retryNotification(leadId, btn) {
    btn.disabled = true;
    btn.textContent = "Sending…";

    try {
      const response = await fetch(
        "/api/inbox/leads/" + encodeURIComponent(leadId) + "/retry-notification",
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          credentials: "same-origin",
          body: JSON.stringify({}),
        }
      );

      if (response.status === 401) {
        window.location.assign("/");
        return;
      }

      const data = await response.json();
      if (data.csrfToken) {
        csrfToken = data.csrfToken;
      }

      if (!response.ok || !data.ok) {
        btn.disabled = false;
        btn.textContent = "Retry email";
        showLiveBanner(
          "error",
          data.message || "Email notification retry failed."
        );
      } else {
        showLiveBanner("success", data.message || "Notification email sent.");
      }

      await fetchLeads(false);
    } catch (_) {
      btn.disabled = false;
      btn.textContent = "Retry email";
      showLiveBanner("error", "Network error while retrying email notification.");
    }
  }

  async function retryScoring(leadId, btn) {
    const originalLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Scoring…";

    try {
      const response = await fetch(
        "/api/inbox/leads/" + encodeURIComponent(leadId) + "/score",
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          credentials: "same-origin",
          body: JSON.stringify({}),
        }
      );

      if (response.status === 401) {
        window.location.assign("/");
        return;
      }

      const data = await response.json();
      if (data.csrfToken) {
        csrfToken = data.csrfToken;
      }

      if (!response.ok || !data.ok) {
        btn.disabled = false;
        btn.textContent = originalLabel;
        showLiveBanner(
          response.status === 202 ? "info" : "error",
          data.message || "AI scoring could not be completed."
        );
      } else {
        showLiveBanner("success", "Lead scored and saved.");
      }

      await fetchLeads(false);
    } catch (_) {
      btn.disabled = false;
      btn.textContent = originalLabel;
      showLiveBanner("error", "Network error while scoring lead.");
    }
  }

  async function updateFollowupStatus(leadId, newStatus, selectEl) {
    if (selectEl.disabled) {
      return;
    }
    const prevStatus = selectEl.getAttribute("data-prev-status") || "New";
    const statusWrap = selectEl.closest(".lead-status-control");
    const stateEl = statusWrap
      ? statusWrap.querySelector(".followup-save-state")
      : null;

    selectEl.disabled = true;
    if (stateEl) {
      stateEl.className = "followup-save-state followup-save-state--saving";
      stateEl.textContent = "Saving…";
    }

    try {
      const response = await fetch(
        "/api/inbox/leads/" + encodeURIComponent(leadId) + "/status",
        {
          method: "PATCH",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          credentials: "same-origin",
          body: JSON.stringify({ status: newStatus }),
        }
      );

      if (response.status === 401) {
        window.location.assign("/");
        return;
      }

      const data = await response.json();
      if (data.csrfToken) {
        csrfToken = data.csrfToken;
      }

      if (!response.ok || !data.ok) {
        selectEl.value = prevStatus;
        const errMsg = data.message || "Unable to update follow-up status.";
        showLiveBanner("error", errMsg);
        if (stateEl) {
          stateEl.className = "followup-save-state followup-save-state--error";
          stateEl.innerHTML = "";
          stateEl.appendChild(createEl("span", "", "Save failed "));
          const retryBtn = createEl(
            "button",
            "btn btn-secondary btn-sm retry-status-btn",
            "Retry"
          );
          retryBtn.type = "button";
          retryBtn.setAttribute("data-lead-id", leadId);
          retryBtn.setAttribute("data-retry-status", newStatus);
          stateEl.appendChild(retryBtn);
        }
        return;
      }

      selectEl.setAttribute("data-prev-status", newStatus);
      await fetchLeads(false);
      // Re-locate stateEl after re-render to show brief "Saved" confirmation
      const refreshedSelect = document.getElementById("status-" + leadId);
      const refreshedState = refreshedSelect
        ? refreshedSelect.parentElement.querySelector(".followup-save-state")
        : null;
      if (refreshedState) {
        refreshedState.className = "followup-save-state followup-save-state--saved";
        refreshedState.textContent = "Saved";
        window.setTimeout(function () {
          if (refreshedState.textContent === "Saved") {
            refreshedState.textContent = "";
          }
        }, 2500);
      }
    } catch (_) {
      selectEl.value = prevStatus;
      showLiveBanner("error", "Network error while saving follow-up status.");
      if (stateEl) {
        stateEl.className = "followup-save-state followup-save-state--error";
        stateEl.innerHTML = "";
        stateEl.appendChild(createEl("span", "", "Network error "));
        const retryBtn = createEl(
          "button",
          "btn btn-secondary btn-sm retry-status-btn",
          "Retry"
        );
        retryBtn.type = "button";
        retryBtn.setAttribute("data-lead-id", leadId);
        retryBtn.setAttribute("data-retry-status", newStatus);
        stateEl.appendChild(retryBtn);
      }
    } finally {
      selectEl.disabled = false;
    }
  }

  function clearFilters() {
    if (searchInput) searchInput.value = "";
    if (statusFilter) statusFilter.value = "";
    if (scoreFilter) scoreFilter.value = "";
    if (sortSelect) sortSelect.value = "newest";
    if (allLeads.length > 0) {
      renderLeads(allLeads);
    } else {
      fetchLeads(false);
    }
  }

  function applyFiltersOrFetch() {
    if (allLeads.length > 0) {
      renderLeads(allLeads);
    } else {
      fetchLeads(false);
    }
  }

  if (searchInput) {
    searchInput.addEventListener("input", applyFiltersOrFetch);
  }
  if (statusFilter) {
    statusFilter.addEventListener("change", applyFiltersOrFetch);
  }
  if (scoreFilter) {
    scoreFilter.addEventListener("change", applyFiltersOrFetch);
  }
  if (sortSelect) {
    sortSelect.addEventListener("change", applyFiltersOrFetch);
  }
  if (clearFiltersBtn) {
    clearFiltersBtn.addEventListener("click", clearFilters);
  }
  if (resetFiltersEmptyBtn) {
    resetFiltersEmptyBtn.addEventListener("click", clearFilters);
  }

  leadsList.addEventListener("change", function (event) {
    const selectEl = event.target.closest(".followup-status-select");
    if (!selectEl) {
      return;
    }
    const leadId = selectEl.getAttribute("data-lead-id");
    if (leadId) {
      updateFollowupStatus(leadId, selectEl.value, selectEl);
    }
  });

  async function deleteLead(leadId, leadName, btn) {
    if (btn.disabled) {
      return;
    }
    const confirmed = window.confirm(
      'Permanently delete "' +
        leadName +
        '"? This action is permanent and cannot be undone.'
    );
    if (!confirmed) {
      return;
    }

    btn.disabled = true;
    btn.textContent = "Deleting…";

    try {
      const response = await fetch(
        "/api/inbox/leads/" + encodeURIComponent(leadId),
        {
          method: "DELETE",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          credentials: "same-origin",
        }
      );

      if (response.status === 401) {
        window.location.assign("/");
        return;
      }

      const data = await response.json();
      if (data.csrfToken) {
        csrfToken = data.csrfToken;
      }

      if (!response.ok || !data.ok) {
        btn.disabled = false;
        btn.textContent = "Delete";
        showLiveBanner(
          "error",
          data.message || "Unable to delete this lead. Please try again."
        );
        return;
      }

      expandedLeadIds.delete(leadId);
      showLiveBanner("success", data.message || "Lead permanently deleted.");
      await fetchLeads(false);
    } catch (_) {
      btn.disabled = false;
      btn.textContent = "Delete";
      showLiveBanner(
        "error",
        "Network error while deleting lead. Please try again."
      );
    }
  }

  function startPolling() {
    if (pollTimer) {
      window.clearInterval(pollTimer);
    }
    pollTimer = window.setInterval(function () {
      if (!document.hidden) {
        fetchLeads(false);
      }
    }, POLL_INTERVAL_MS);
  }

  if (refreshBtn) {
    refreshBtn.addEventListener("click", function () {
      fetchLeads(true);
    });
  }

  leadsList.addEventListener("click", function (event) {
    const detailsBtn = event.target.closest(".details-toggle-btn");
    if (detailsBtn) {
      const leadId = detailsBtn.getAttribute("data-lead-id");
      const panel = leadId ? document.getElementById("details-" + leadId) : null;
      if (leadId && panel) {
        const willExpand =
          panel.hidden || panel.classList.contains("is-hidden");
        if (willExpand) {
          expandedLeadIds.add(leadId);
        } else {
          expandedLeadIds.delete(leadId);
        }
        panel.hidden = !willExpand;
        panel.classList.toggle("is-hidden", !willExpand);
        detailsBtn.setAttribute("aria-expanded", willExpand ? "true" : "false");
        detailsBtn.textContent = willExpand ? "Hide details" : "Details";
      }
      return;
    }

    const retryBtn = event.target.closest(".retry-notify-btn");
    if (retryBtn) {
      const leadId = retryBtn.getAttribute("data-retry-id");
      if (leadId) {
        retryNotification(leadId, retryBtn);
      }
      return;
    }

    const scoreBtn = event.target.closest(".retry-score-btn");
    if (scoreBtn) {
      const leadId = scoreBtn.getAttribute("data-score-id");
      if (leadId) {
        retryScoring(leadId, scoreBtn);
      }
      return;
    }

    const retryStatusBtn = event.target.closest(".retry-status-btn");
    if (retryStatusBtn) {
      const leadId = retryStatusBtn.getAttribute("data-lead-id");
      const targetStatus = retryStatusBtn.getAttribute("data-retry-status");
      const selectEl = leadId ? document.getElementById("status-" + leadId) : null;
      if (leadId && targetStatus && selectEl) {
        selectEl.value = targetStatus;
        updateFollowupStatus(leadId, targetStatus, selectEl);
      }
      return;
    }

    const deleteBtn = event.target.closest(".delete-lead-btn");
    if (deleteBtn) {
      const leadId = deleteBtn.getAttribute("data-delete-id");
      const leadName = deleteBtn.getAttribute("data-lead-name") || "this lead";
      if (leadId) {
        deleteLead(leadId, leadName, deleteBtn);
      }
    }
  });

  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) {
      fetchLeads(false);
    }
  });

  // Format initial server-rendered timestamps + elapsed time cleanly
  leadsList.querySelectorAll(".lead-card__time").forEach(function (el) {
    const dt = el.getAttribute("datetime");
    if (dt) {
      const t = formatTimestamp(dt);
      const e = formatElapsed(dt);
      el.textContent = e ? t + " · " + e : t;
    }
  });

  // Hydrate allLeads from initial API fetch so client filtering works immediately
  fetchLeads(false);
  startPolling();
})();
