/* ==========================================================================
   Agent Trio — Reusable UI Interactions (No external JS dependencies)
   ========================================================================== */

(function () {
  "use strict";

  function initPasswordToggles() {
    var toggleButtons = document.querySelectorAll("[data-password-toggle]");
    toggleButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        var targetId = btn.getAttribute("data-password-toggle");
        if (!targetId) return;
        var input = document.getElementById(targetId);
        if (!input) return;

        var isHidden = input.getAttribute("type") === "password";
        input.setAttribute("type", isHidden ? "text" : "password");
        btn.setAttribute("aria-pressed", isHidden ? "true" : "false");
        btn.setAttribute("aria-label", isHidden ? "Hide password" : "Show password");

        var showIcon = btn.querySelector("[data-icon-show]");
        var hideIcon = btn.querySelector("[data-icon-hide]");
        if (showIcon && hideIcon) {
          showIcon.classList.toggle("is-hidden", isHidden);
          hideIcon.classList.toggle("is-hidden", !isHidden);
        }

        input.focus({ preventScroll: true });
      });
    });
  }

  function initMobileNav() {
    var toggle = document.querySelector("[data-nav-toggle]");
    var nav = document.getElementById("primary-navigation");
    if (!toggle || !nav) return;

    toggle.addEventListener("click", function () {
      var expanded = toggle.getAttribute("aria-expanded") === "true";
      toggle.setAttribute("aria-expanded", expanded ? "false" : "true");
      nav.classList.toggle("is-open", !expanded);
    });

    nav.querySelectorAll("a.nav-link").forEach(function (link) {
      link.addEventListener("click", function () {
        if (nav.classList.contains("is-open")) {
          nav.classList.remove("is-open");
          toggle.setAttribute("aria-expanded", "false");
        }
      });
    });
  }

  function initAlertDismiss() {
    document.querySelectorAll("[data-alert-dismiss]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var alertEl = btn.closest("[data-alert]");
        if (alertEl) {
          alertEl.remove();
        }
      });
    });
  }

  function initLoadingForms() {
    function resetDisabledButtons() {
      document.querySelectorAll("form[data-loading-form] [type='submit']").forEach(function (btn) {
        btn.disabled = false;
        var spinner = btn.querySelector("[data-btn-spinner]");
        if (spinner) {
          spinner.classList.add("is-hidden");
        }
      });
    }

    window.addEventListener("pageshow", resetDisabledButtons);

    document.querySelectorAll("form[data-loading-form]").forEach(function (form) {
      form.addEventListener("submit", function () {
        var submitBtn = form.querySelector("[type='submit']");
        if (!submitBtn) return;
        submitBtn.disabled = true;
        var spinner = submitBtn.querySelector("[data-btn-spinner]");
        if (spinner) {
          spinner.classList.remove("is-hidden");
        }
      });
    });
  }

  function initConfirmModal() {
    var backdrop = document.getElementById("confirm-modal");
    if (!backdrop) return;

    var titleEl = document.getElementById("confirm-modal-title");
    var bodyEl = document.getElementById("confirm-modal-body");
    var confirmBtn = document.getElementById("confirm-modal-accept");
    var cancelBtn = document.getElementById("confirm-modal-cancel");
    var pendingForm = null;
    var lastFocused = null;

    function closeModal() {
      backdrop.classList.add("is-hidden");
      pendingForm = null;
      if (lastFocused && typeof lastFocused.focus === "function") {
        lastFocused.focus();
      }
    }

    document.querySelectorAll("[data-confirm-trigger]").forEach(function (trigger) {
      trigger.addEventListener("click", function (event) {
        var form = trigger.closest("form");
        if (!form) return;
        event.preventDefault();
        lastFocused = trigger;
        pendingForm = form;
        titleEl.textContent = trigger.getAttribute("data-confirm-title") || "Confirm action";
        bodyEl.textContent =
          trigger.getAttribute("data-confirm-message") ||
          "Are you sure you want to proceed?";
        confirmBtn.textContent = trigger.getAttribute("data-confirm-label") || "Confirm";
        backdrop.classList.remove("is-hidden");
        cancelBtn.focus();
      });
    });

    confirmBtn.addEventListener("click", function () {
      if (pendingForm) {
        var formToSubmit = pendingForm;
        pendingForm = null;
        confirmBtn.disabled = true;
        confirmBtn.textContent = "Working...";
        formToSubmit.submit();
      }
    });

    cancelBtn.addEventListener("click", closeModal);
    backdrop.addEventListener("click", function (event) {
      if (event.target === backdrop) {
        closeModal();
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !backdrop.classList.contains("is-hidden")) {
        closeModal();
      }
    });
  }

  function initScrollReveal() {
    var items = document.querySelectorAll("[data-reveal]");
    if (!items.length) return;

    var reducedMotion =
      window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reducedMotion || typeof IntersectionObserver === "undefined") {
      items.forEach(function (el) {
        el.classList.add("is-revealed");
      });
      return;
    }

    document.documentElement.classList.add("js-reveal");
    var observer = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-revealed");
            observer.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.1 }
    );

    items.forEach(function (el) {
      observer.observe(el);
    });
  }

  function initMacosDock() {
    var dockItems = Array.prototype.slice.call(
      document.querySelectorAll("[data-dock-item]")
    );
    if (!dockItems.length) return;

    function clearNeighbors() {
      dockItems.forEach(function (el) {
        el.classList.remove("is-dock-hovered", "is-dock-neighbor");
      });
    }

    dockItems.forEach(function (item, index) {
      item.addEventListener("mouseenter", function () {
        clearNeighbors();
        item.classList.add("is-dock-hovered");
        if (dockItems[index - 1]) {
          dockItems[index - 1].classList.add("is-dock-neighbor");
        }
        if (dockItems[index + 1]) {
          dockItems[index + 1].classList.add("is-dock-neighbor");
        }
      });
      item.addEventListener("mouseleave", clearNeighbors);
    });
  }

  function initStudioTabs() {
    var tabButtons = Array.prototype.slice.call(document.querySelectorAll("[data-studio-tab]"));
    var panes = document.querySelectorAll("[data-studio-pane]");
    if (!tabButtons.length || !panes.length) return;

    function activateTab(btn) {
      var target = btn.getAttribute("data-studio-tab");
      tabButtons.forEach(function (b) {
        var active = b === btn;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-selected", active ? "true" : "false");
      });
      panes.forEach(function (pane) {
        pane.classList.toggle(
          "is-active",
          pane.getAttribute("data-studio-pane") === target
        );
      });
    }

    tabButtons.forEach(function (btn, idx) {
      btn.addEventListener("click", function () {
        activateTab(btn);
      });
      btn.addEventListener("keydown", function (event) {
        var nextIdx = null;
        if (event.key === "ArrowRight") nextIdx = (idx + 1) % tabButtons.length;
        if (event.key === "ArrowLeft") nextIdx = (idx - 1 + tabButtons.length) % tabButtons.length;
        if (nextIdx !== null) {
          event.preventDefault();
          activateTab(tabButtons[nextIdx]);
          tabButtons[nextIdx].focus();
        }
      });
    });
  }

  function initAiStudio() {
    var root = document.getElementById("ai-studio-root");
    var triggerBtn = document.querySelector("[data-ai-run-trigger]");
    if (!root || !triggerBtn) return;

    var spinner = document.getElementById("ai-generate-spinner");
    var labelEl = document.getElementById("ai-generate-label");
    var feedbackEl = document.getElementById("ai-studio-feedback");
    var stageSummaryEl = document.getElementById("ai-workflow-stage-text");
    var correctionSummaryEl = document.getElementById("ai-correction-summary");
    var previewBadgeEl = document.getElementById("ai-preview-status-badge");
    var versionSelect = document.getElementById("ai-plan-version-select");
    var latestRunSnapshot = null;

    var runUrl = root.getAttribute("data-run-url");
    var runsUrl = root.getAttribute("data-runs-url");
    var plansUrl = root.getAttribute("data-plans-url");
    var latestPlanUrl = root.getAttribute("data-latest-plan-url");
    var vendorsUrl = root.getAttribute("data-vendors-url");
    var assistantUrl = root.getAttribute("data-assistant-url");
    var decisionRoomUrl = root.getAttribute("data-decision-room-url");
    var comparePlansUrl = root.getAttribute("data-compare-plans-url");
    var eventCurrency = root.getAttribute("data-event-currency") || "USD";
    var currentPlan = null;
    var activeVendorCategory = "";

    var roleStepMeta = {
      mastermind: { step: "Step 1", idle: "Maps priorities and milestones" },
      workhorse: { step: "Step 2", idle: "Builds schedule, estimates, and tasks" },
      devils_advocate: { step: "Step 3", idle: "Checks timing gaps and risks" }
    };

    function getCsrfToken() {
      var meta = document.querySelector('meta[name="csrf-token"]');
      return meta ? meta.getAttribute("content") : "";
    }

    function createEl(tag, className, text) {
      var el = document.createElement(tag);
      if (className) el.className = className;
      if (text !== undefined && text !== null) el.textContent = String(text);
      return el;
    }

    function showFeedback(message, isError) {
      if (!feedbackEl) return;
      feedbackEl.textContent = "";
      if (!message) {
        feedbackEl.classList.add("is-hidden");
        return;
      }
      var alertBox = createEl("div", "alert " + (isError ? "alert-error" : "alert-success"));
      alertBox.appendChild(createEl("span", "", message));
      feedbackEl.appendChild(alertBox);
      feedbackEl.classList.remove("is-hidden");
    }

    function setAgentBadge(role, statusText, variantClass, metaText) {
      var card = document.querySelector('[data-agent-card="' + role + '"]');
      var badge = document.querySelector('[data-agent-status="' + role + '"]');
      var meta = document.querySelector('[data-agent-meta="' + role + '"]');
      if (card) {
        card.classList.remove("is-running", "is-failed");
        if (variantClass === "badge-info") card.classList.add("is-running");
        if (variantClass === "badge-error") card.classList.add("is-failed");
      }
      if (badge) {
        badge.className = "badge " + variantClass;
        badge.textContent = statusText;
      }
      if (meta && metaText) {
        meta.textContent = metaText;
      }
    }

    function renderCorrectionSummary(run) {
      if (!correctionSummaryEl) return;
      correctionSummaryEl.textContent = "";
      var summary = run && run.correction_summary;
      if (!summary) {
        correctionSummaryEl.classList.add("is-hidden");
        return;
      }
      var attemptsUsed = Number(summary.attempts_used || 0);
      var maxAttempts = Number(summary.max_attempts || 3);
      var resolved = Array.isArray(summary.resolved_issues) ? summary.resolved_issues : [];
      var unresolved = Array.isArray(summary.unresolved_issues) ? summary.unresolved_issues : [];
      var feedback = summary.latest_feedback || "";

      if (attemptsUsed === 0 && !resolved.length && !feedback) {
        correctionSummaryEl.classList.add("is-hidden");
        return;
      }

      var head = createEl("div", "ai-correction-head");
      head.appendChild(createEl("span", "badge badge-info", "Correction Attempt " + attemptsUsed + "/" + maxAttempts));
      head.appendChild(createEl("span", "badge badge-success", "Resolved: " + resolved.length));
      head.appendChild(
        createEl(
          "span",
          "badge " + (unresolved.length > 0 ? "badge-warning" : "badge-neutral"),
          "Unresolved: " + unresolved.length
        )
      );
      correctionSummaryEl.appendChild(head);

      if (feedback) {
        var fb = createEl("p", "ai-correction-feedback");
        fb.appendChild(createEl("strong", "", "Feedback to Workhorse: "));
        fb.appendChild(document.createTextNode(feedback));
        correctionSummaryEl.appendChild(fb);
      }
      correctionSummaryEl.classList.remove("is-hidden");
    }

    function updateAgentCardsFromRun(run, plan) {
      if (!run) return;
      latestRunSnapshot = run;
      var summary = run.correction_summary || {};
      var stageStatuses = summary.stage_statuses || {};
      var attemptsUsed = Number(summary.attempts_used || 0);
      var maxAttempts = Number(summary.max_attempts || 3);
      var logsByRole = {};
      (run.logs || []).forEach(function (log) {
        logsByRole[log.agent_role] = log;
      });

      var isActive = run.status === "pending" || run.status === "running";
      var currentStage = run.current_stage || "queued";
      var overviewEmpty = document.getElementById("ai-overview-empty-state");
      if (overviewEmpty && isActive) {
        var emptyTitle = overviewEmpty.querySelector(".empty-state-title");
        var emptyText = overviewEmpty.querySelector(".empty-state-text");
        if (emptyTitle) emptyTitle.textContent = "AI Planning in Progress";
        if (emptyText) emptyText.textContent = "Mastermind, Workhorse, and Devil's Advocate are generating your event plan. It will appear here automatically as soon as it is ready.";
      }

      ["mastermind", "workhorse", "devils_advocate"].forEach(function (role) {
        var log = logsByRole[role];
        var stepInfo = roleStepMeta[role] || { step: "Step", idle: "" };
        if (isActive && role === "mastermind" && !log && (currentStage === "queued" || currentStage === "mastermind")) {
          setAgentBadge(role, "Running", "badge-info", "Analyzing event requirements");
          return;
        }
        if (isActive && role === "workhorse" && currentStage === "workhorse") {
          setAgentBadge(
            role,
            log ? "Correcting" : "Running",
            "badge-info",
            log ? "Applying Devil's Advocate feedback (attempt " + (attemptsUsed + 1) + "/" + maxAttempts + ")" : "Building schedule, budget & checklist"
          );
          return;
        }
        if (isActive && role === "devils_advocate" && currentStage === "devils_advocate") {
          setAgentBadge(role, "Reviewing", "badge-info", "Checking timing gaps, costs, and risks");
          return;
        }
        if (!log) {
          if (isActive) {
            var waitText = role === "workhorse" ? "Waiting for strategy" : (role === "devils_advocate" ? "Waiting for initial plan" : "Waiting to start");
            setAgentBadge(role, "Waiting", "badge-neutral", waitText);
            return;
          }
          setAgentBadge(
            role,
            run.status === "failed" ? "Skipped" : "Ready",
            "badge-neutral",
            run.status === "failed" ? stepInfo.step + " · Skipped after earlier issue" : stepInfo.step + " · " + stepInfo.idle
          );
          return;
        }
        var ok = log.status === "success";
        var durationText = log.latency_ms ? " in " + (log.latency_ms / 1000).toFixed(1) + "s" : "";
        if (role === "workhorse" && ok) {
          var wStage = stageStatuses.workhorse || "completed";
          var wLabel = wStage === "corrected" ? "Corrected" : "Completed";
          var wMeta = wStage === "corrected"
            ? "Corrected (attempt " + attemptsUsed + "/" + maxAttempts + ")" + durationText
            : stepInfo.step + " completed" + durationText;
          setAgentBadge(role, wLabel, "badge-success", wMeta);
          return;
        }
        if (role === "devils_advocate" && ok) {
          var dStage = stageStatuses.devils_advocate || "passed";
          if (dStage === "issues_detected") {
            var count = Number(summary.unresolved_actionable_count || 0);
            setAgentBadge(
              role,
              "Review Findings",
              "badge-warning",
              "Review findings" + (count > 0 ? " (" + count + " actionable)" : "") + durationText
            );
          } else {
            setAgentBadge(role, "Passed", "badge-success", "Review passed" + durationText);
          }
          return;
        }
        setAgentBadge(
          role,
          ok ? "Completed" : "Failed",
          ok ? "badge-success" : "badge-error",
          ok ? stepInfo.step + " completed" + durationText : stepInfo.step + " did not complete"
        );
      });

      renderCorrectionSummary(run);

      if (stageSummaryEl) {
        if (isActive) {
          if (currentStage === "saving") {
            stageSummaryEl.textContent = "Saving your generated event plan...";
          } else if (currentStage === "devils_advocate") {
            stageSummaryEl.textContent = "Devil's Advocate is reviewing schedule, budget, and risks...";
          } else if (currentStage === "workhorse") {
            stageSummaryEl.textContent = "Workhorse is generating schedule, budget estimates, and checklist...";
          } else {
            stageSummaryEl.textContent = "AI Planning Started — Mastermind is analyzing your event requirements...";
          }
        } else if (run.status === "completed") {
          var planLabel = plan && plan.status ? String(plan.status).replace(/_/g, " ") : "draft";
          var versionText = plan && plan.version_number ? "Version " + plan.version_number + " saved as " + planLabel : "Plan saved as " + planLabel;
          if (attemptsUsed > 0) {
            versionText += " · Correction attempt " + attemptsUsed + "/" + maxAttempts;
          }
          stageSummaryEl.textContent = versionText + ".";
        } else if (run.status === "failed") {
          stageSummaryEl.textContent = "Plan generation paused early. Review the notice above and retry when ready.";
        } else {
          stageSummaryEl.textContent = "Preparing your tailored event plan...";
        }
      }
      if (previewBadgeEl && plan) {
        var isNeedsReview = plan.status === "needs_review";
        previewBadgeEl.className = "badge " + (isNeedsReview ? "badge-warning" : "badge-info");
        previewBadgeEl.textContent = "Draft v" + plan.version_number + " · " + (isNeedsReview ? "Needs Review" : "Draft");
      }
    }

    function mutateWorkspace(url, method, payload, onDone) {
      showFeedback("", false);
      fetch(url, {
        method: method,
        headers: {
          "Accept": "application/json",
          "Content-Type": "application/json",
          "X-CSRFToken": getCsrfToken()
        },
        body: JSON.stringify(payload || {})
      })
        .then(function (resp) {
          return resp.json().then(function (body) {
            return { ok: resp.ok, body: body };
          });
        })
        .then(function (res) {
          if (res.ok && res.body && res.body.data && res.body.data.plan) {
            renderPlan(res.body.data.plan);
            showFeedback("Workspace updated and revalidated.", false);
          } else {
            var errMsg = (res.body && res.body.error && res.body.error.message) || "Unable to save workspace change.";
            showFeedback(errMsg, true);
          }
          if (onDone) onDone();
        })
        .catch(function () {
          showFeedback("Network error while saving workspace change.", true);
          if (onDone) onDone();
        });
    }

    function renderPlan(plan) {
      if (!plan) return;
      currentPlan = plan;
      var overviewPane = document.getElementById("ai-pane-overview");
      var schedulePane = document.getElementById("ai-pane-schedule");
      var budgetPane = document.getElementById("ai-pane-budget");
      var checklistPane = document.getElementById("ai-pane-checklist");
      var reviewPane = document.getElementById("ai-pane-review");

      if (overviewPane) {
        overviewPane.textContent = "";
        var grid = createEl("div", "ai-outputs-grid");
        var m = plan.mastermind_output || {};
        var w = plan.workhorse_output || {};
        var d = plan.devils_advocate_output || {};

        var mBox = createEl("div", "ai-output-box");
        mBox.appendChild(createEl("h4", "", "1. Strategy Overview"));
        mBox.appendChild(createEl("p", "", m.event_analysis || ""));
        mBox.appendChild(createEl("p", "", "Approach: " + (m.planning_strategy || "")));
        if (Array.isArray(m.task_categories) && m.task_categories.length) {
          mBox.appendChild(createEl("h5", "", "Task Breakdown & Priorities"));
          var mCats = document.createElement("ul");
          m.task_categories.forEach(function (cat) {
            var cLi = document.createElement("li");
            cLi.appendChild(createEl("strong", "", cat.name || ""));
            cLi.appendChild(document.createTextNode(" (" + String(cat.priority || "").toUpperCase() + " · " + (cat.target_budget_share_percent || 0) + "%)"));
            mCats.appendChild(cLi);
          });
          mBox.appendChild(mCats);
        }
        if (Array.isArray(m.assumptions) && m.assumptions.length) {
          mBox.appendChild(createEl("h5", "", "Key Assumptions"));
          var mList = document.createElement("ul");
          m.assumptions.forEach(function (a) { mList.appendChild(createEl("li", "", a)); });
          mBox.appendChild(mList);
        }

        var wBox = createEl("div", "ai-output-box");
        wBox.appendChild(createEl("h4", "", "2. Plan Summary"));
        wBox.appendChild(createEl("p", "", w.plan_summary || ""));
        var costP = createEl("p", "", "Estimated Total: " + (plan.currency || "USD") + " " + (plan.total_estimated_cost || "0.00") + " ");
        costP.appendChild(createEl("span", "badge badge-warning", "AI Estimate"));
        wBox.appendChild(costP);
        if (Array.isArray(w.planning_assumptions) && w.planning_assumptions.length) {
          wBox.appendChild(createEl("h5", "", "Planning Notes"));
          var wList = document.createElement("ul");
          w.planning_assumptions.forEach(function (note) { wList.appendChild(createEl("li", "", note)); });
          wBox.appendChild(wList);
        }

        var dBox = createEl("div", "ai-output-box");
        dBox.appendChild(createEl("h4", "", "3. Feasibility Review"));
        dBox.appendChild(createEl("p", "", d.overall_assessment || ""));
        var statusP = createEl("p", "", "Review Status: ");
        statusP.appendChild(createEl("span", "badge badge-warning", String(d.review_status || "needs_revision").replace(/_/g, " ")));
        dBox.appendChild(statusP);

        grid.appendChild(mBox);
        grid.appendChild(wBox);
        grid.appendChild(dBox);
        overviewPane.appendChild(grid);
      }

      if (schedulePane) {
        schedulePane.textContent = "";
        var items = plan.schedule_items || [];
        var schedMetrics = (plan.workspace_metrics && plan.workspace_metrics.schedule) || {};
        var conflictIndices = schedMetrics.conflict_indices || [];
        var conflicts = schedMetrics.conflicts || [];

        if (conflicts.length) {
          var conflictBanner = createEl("div", "alert alert-error workspace-alert");
          conflictBanner.appendChild(createEl("strong", "", "Schedule Conflicts: "));
          conflictBanner.appendChild(document.createTextNode(conflicts.join(" ")));
          schedulePane.appendChild(conflictBanner);
        }

        var schedActions = createEl("div", "workspace-toolbar");
        var addSchedBtn = createEl("button", "btn btn-secondary btn-sm", "+ Add Schedule Item");
        addSchedBtn.type = "button";
        schedulePane.appendChild(schedActions);
        schedActions.appendChild(addSchedBtn);

        var schedFormWrap = createEl("div", "workspace-inline-form is-hidden");
        schedulePane.appendChild(schedFormWrap);

        function openScheduleForm(editIdx, existing) {
          schedFormWrap.textContent = "";
          schedFormWrap.classList.remove("is-hidden");
          var formTitle = createEl("h4", "", existing ? "Edit Schedule Block" : "New Schedule Block");
          schedFormWrap.appendChild(formTitle);

          var grid = createEl("div", "form-grid-2");
          function makeInput(labelText, type, val, placeholder) {
            var wrap = createEl("div", "form-group");
            wrap.appendChild(createEl("label", "form-label", labelText));
            var inp = document.createElement("input");
            inp.type = type;
            inp.className = "form-input";
            inp.value = val !== undefined && val !== null ? String(val) : "";
            if (placeholder) inp.placeholder = placeholder;
            wrap.appendChild(inp);
            grid.appendChild(wrap);
            return inp;
          }
          var inpTitle = makeInput("Title", "text", existing && existing.title, "Keynote Session");
          var inpCat = makeInput("Category", "text", existing && existing.category, "Program");
          var inpOffset = makeInput("Start Offset (min)", "number", existing ? existing.start_offset_minutes : 0, "0");
          var inpDur = makeInput("Duration (min)", "number", existing ? existing.duration_minutes : 30, "30");
          var inpRole = makeInput("Owner / Role", "text", existing && existing.assigned_role, "Event Host");
          var inpNotes = makeInput("Notes", "text", existing && existing.notes, "Optional notes");
          schedFormWrap.appendChild(grid);

          var btnRow = createEl("div", "workspace-form-actions");
          var saveBtn = createEl("button", "btn btn-primary btn-sm", existing ? "Save Item" : "Add Item");
          saveBtn.type = "button";
          var cancelBtn = createEl("button", "btn btn-outline btn-sm", "Cancel");
          cancelBtn.type = "button";
          cancelBtn.addEventListener("click", function () { schedFormWrap.classList.add("is-hidden"); });
          saveBtn.addEventListener("click", function () {
            saveBtn.disabled = true;
            var url = plansUrl + "/" + plan.id + "/schedule" + (existing ? "/" + editIdx : "");
            mutateWorkspace(url, existing ? "PATCH" : "POST", {
              title: inpTitle.value,
              category: inpCat.value,
              start_offset_minutes: Number(inpOffset.value),
              duration_minutes: Number(inpDur.value),
              assigned_role: inpRole.value,
              notes: inpNotes.value,
              expected_updated_at: plan.updated_at
            }, function () { saveBtn.disabled = false; });
          });
          btnRow.appendChild(cancelBtn);
          btnRow.appendChild(saveBtn);
          schedFormWrap.appendChild(btnRow);
        }

        addSchedBtn.addEventListener("click", function () { openScheduleForm(null, null); });

        if (!items.length) {
          var emptySched = createEl("div", "empty-state ai-empty-state");
          emptySched.appendChild(createEl("p", "", "No schedule blocks generated yet."));
          schedulePane.appendChild(emptySched);
        } else {
          var wrap = createEl("div", "ai-table-wrap");
          var table = createEl("table", "ai-table");
          var thead = document.createElement("thead");
          var headRow = document.createElement("tr");
          ["Offset", "Duration", "Activity", "Category", "Owner / Role", "Actions"].forEach(function (col) {
            headRow.appendChild(createEl("th", "", col));
          });
          thead.appendChild(headRow);
          table.appendChild(thead);
          var tbody = document.createElement("tbody");
          items.forEach(function (item, idx) {
            var tr = document.createElement("tr");
            if (conflictIndices.indexOf(idx) !== -1) {
              tr.className = "workspace-row-conflict";
            }
            var rawOffset = Number(item.start_offset_minutes || 0);
            var dayNum = Math.floor(rawOffset / 1440) + 1;
            var dayOffset = rawOffset % 1440;
            tr.appendChild(createEl("td", "tabular-nums", "Day " + dayNum + " · +" + dayOffset + "m"));
            tr.appendChild(createEl("td", "tabular-nums", item.duration_minutes + "m"));
            var tdTitle = document.createElement("td");
            tdTitle.appendChild(createEl("strong", "", item.title));
            if (item.notes) {
              tdTitle.appendChild(createEl("div", "ai-checklist-meta", item.notes));
            }
            tr.appendChild(tdTitle);
            tr.appendChild(createEl("td", "", item.category));
            tr.appendChild(createEl("td", "", item.assigned_role));

            var tdAct = createEl("td", "workspace-row-actions");
            var upBtn = createEl("button", "btn btn-outline btn-xs", "↑");
            upBtn.type = "button";
            upBtn.title = "Move up";
            upBtn.disabled = idx === 0;
            upBtn.addEventListener("click", function () {
              var order = items.map(function (_, i) { return i; });
              var tmp = order[idx - 1];
              order[idx - 1] = order[idx];
              order[idx] = tmp;
              mutateWorkspace(plansUrl + "/" + plan.id + "/schedule/reorder", "POST", {
                ordered_indices: order,
                expected_updated_at: plan.updated_at
              });
            });

            var downBtn = createEl("button", "btn btn-outline btn-xs", "↓");
            downBtn.type = "button";
            downBtn.title = "Move down";
            downBtn.disabled = idx === items.length - 1;
            downBtn.addEventListener("click", function () {
              var order = items.map(function (_, i) { return i; });
              var tmp = order[idx + 1];
              order[idx + 1] = order[idx];
              order[idx] = tmp;
              mutateWorkspace(plansUrl + "/" + plan.id + "/schedule/reorder", "POST", {
                ordered_indices: order,
                expected_updated_at: plan.updated_at
              });
            });

            var editBtn = createEl("button", "btn btn-secondary btn-xs", "Edit");
            editBtn.type = "button";
            editBtn.addEventListener("click", function () { openScheduleForm(idx, item); });

            var delBtn = createEl("button", "btn btn-danger btn-xs", "Delete");
            delBtn.type = "button";
            delBtn.addEventListener("click", function () {
              if (!window.confirm("Delete schedule block '" + item.title + "'?")) return;
              mutateWorkspace(plansUrl + "/" + plan.id + "/schedule/" + idx, "DELETE", {
                expected_updated_at: plan.updated_at
              });
            });

            tdAct.appendChild(upBtn);
            tdAct.appendChild(downBtn);
            tdAct.appendChild(editBtn);
            tdAct.appendChild(delBtn);
            tr.appendChild(tdAct);
            tbody.appendChild(tr);
          });
          table.appendChild(tbody);
          wrap.appendChild(table);
          schedulePane.appendChild(wrap);
        }
      }

      if (budgetPane) {
        budgetPane.textContent = "";
        var budgets = plan.budget_items || [];
        var bMetrics = (plan.workspace_metrics && plan.workspace_metrics.budget) || {};
        var curr = plan.currency || "USD";

        if (bMetrics.is_actual_over_budget) {
          var overAlert = createEl("div", "alert alert-error workspace-alert");
          overAlert.appendChild(createEl("strong", "", "Budget Overrun: "));
          overAlert.appendChild(document.createTextNode("Actual recorded spending (" + curr + " " + bMetrics.total_actual + ") exceeds event budget (" + curr + " " + bMetrics.event_budget + ")."));
          budgetPane.appendChild(overAlert);
        }

        var bar = createEl("div", "ai-budget-total-bar workspace-budget-metrics");
        bar.appendChild(createEl("span", "", "Event Cap: " + curr + " " + (bMetrics.event_budget || plan.total_estimated_cost)));
        bar.appendChild(createEl("span", "", "Estimated: " + curr + " " + (bMetrics.total_estimated || plan.total_estimated_cost)));
        bar.appendChild(createEl("span", "", "Actual: " + curr + " " + (bMetrics.total_actual || "0.00")));
        bar.appendChild(createEl("strong", "", "Remaining: " + curr + " " + (bMetrics.remaining_actual || bMetrics.remaining_estimated || "0.00")));
        budgetPane.appendChild(bar);

        var budgetFormWrap = createEl("div", "workspace-inline-form is-hidden");
        budgetPane.appendChild(budgetFormWrap);

        function openBudgetEdit(idx, b) {
          budgetFormWrap.textContent = "";
          budgetFormWrap.classList.remove("is-hidden");
          budgetFormWrap.appendChild(createEl("h4", "", "Edit Budget Line: " + b.category));
          var grid = createEl("div", "form-grid-2");
          function makeBInput(labelText, type, val) {
            var wrap = createEl("div", "form-group");
            wrap.appendChild(createEl("label", "form-label", labelText));
            var inp = document.createElement("input");
            inp.type = type;
            inp.className = "form-input";
            if (type === "number") { inp.step = "0.01"; inp.min = "0"; }
            inp.value = val !== undefined && val !== null ? String(val) : "";
            wrap.appendChild(inp);
            grid.appendChild(wrap);
            return inp;
          }
          var inpCat = makeBInput("Category", "text", b.category);
          var inpEst = makeBInput("Estimated Amount (" + curr + ")", "number", b.estimated_amount);
          var inpAct = makeBInput("Actual Spend (" + curr + ")", "number", b.actual_amount);
          var inpRat = makeBInput("Notes / Rationale", "text", b.rationale);

          var srcWrap = createEl("div", "form-group");
          srcWrap.appendChild(createEl("label", "form-label", "Price Source"));
          var selSrc = document.createElement("select");
          selSrc.className = "form-select";
          [["ai_estimate", "AI Estimate"], ["user_input", "User Input"], ["verified_quote", "Verified Quote"]].forEach(function (optPair) {
            var o = document.createElement("option");
            o.value = optPair[0];
            o.textContent = optPair[1];
            if ((b.price_source || "ai_estimate") === optPair[0]) o.selected = true;
            selSrc.appendChild(o);
          });
          srcWrap.appendChild(selSrc);
          grid.appendChild(srcWrap);
          budgetFormWrap.appendChild(grid);

          var btnRow = createEl("div", "workspace-form-actions");
          var cancelBtn = createEl("button", "btn btn-outline btn-sm", "Cancel");
          cancelBtn.type = "button";
          cancelBtn.addEventListener("click", function () { budgetFormWrap.classList.add("is-hidden"); });
          var saveBtn = createEl("button", "btn btn-primary btn-sm", "Save Budget Line");
          saveBtn.type = "button";
          saveBtn.addEventListener("click", function () {
            saveBtn.disabled = true;
            var payload = {
              category: inpCat.value,
              estimated_amount: inpEst.value,
              rationale: inpRat.value,
              price_source: selSrc.value,
              expected_updated_at: plan.updated_at
            };
            if (inpAct.value.trim() === "") {
              payload.clear_actual_amount = true;
            } else {
              payload.actual_amount = inpAct.value.trim();
            }
            mutateWorkspace(plansUrl + "/" + plan.id + "/budget/" + idx, "PATCH", payload, function () {
              saveBtn.disabled = false;
            });
          });
          btnRow.appendChild(cancelBtn);
          btnRow.appendChild(saveBtn);
          budgetFormWrap.appendChild(btnRow);
        }

        if (!budgets.length) {
          var emptyB = createEl("div", "empty-state ai-empty-state");
          emptyB.appendChild(createEl("p", "", "No budget breakdown generated yet."));
          budgetPane.appendChild(emptyB);
        } else {
          var bWrap = createEl("div", "ai-table-wrap");
          var bTable = createEl("table", "ai-table");
          var bHead = document.createElement("thead");
          var bHeadRow = document.createElement("tr");
          ["Category", "Estimated", "Actual", "Source", "Action"].forEach(function (col) {
            bHeadRow.appendChild(createEl("th", "", col));
          });
          bHead.appendChild(bHeadRow);
          bTable.appendChild(bHead);
          var bBody = document.createElement("tbody");
          budgets.forEach(function (b, idx) {
            var catMetric = (bMetrics.categories && bMetrics.categories[idx]) || {};
            var tr = document.createElement("tr");
            if (catMetric.is_overspent) tr.className = "workspace-row-conflict";
            var tdCat = document.createElement("td");
            tdCat.appendChild(createEl("strong", "", b.category));
            if (b.rationale) tdCat.appendChild(createEl("div", "ai-checklist-meta", b.rationale));
            tr.appendChild(tdCat);
            tr.appendChild(createEl("td", "tabular-nums", curr + " " + Number(b.estimated_amount || 0).toFixed(2)));
            var actText = b.actual_amount !== null && b.actual_amount !== undefined && b.actual_amount !== ""
              ? curr + " " + Number(b.actual_amount).toFixed(2) + " (" + (catMetric.utilization_percent || "0.0") + "%)"
              : "—";
            tr.appendChild(createEl("td", "tabular-nums", actText));
            var tdSrc = document.createElement("td");
            var srcVal = String(b.price_source || "ai_estimate");
            var srcBadgeClass = srcVal === "verified_quote" ? "badge-success" : (srcVal === "user_input" ? "badge-info" : "badge-warning");
            tdSrc.appendChild(createEl("span", "badge " + srcBadgeClass, srcVal.replace(/_/g, " ").toUpperCase()));
            tr.appendChild(tdSrc);
            var tdAct = createEl("td", "");
            var editBBtn = createEl("button", "btn btn-secondary btn-xs", "Edit");
            editBBtn.type = "button";
            editBBtn.addEventListener("click", function () { openBudgetEdit(idx, b); });
            tdAct.appendChild(editBBtn);
            tr.appendChild(tdAct);
            bBody.appendChild(tr);
          });
          bTable.appendChild(bBody);
          bWrap.appendChild(bTable);
          budgetPane.appendChild(bWrap);
        }
      }

      if (checklistPane) {
        checklistPane.textContent = "";
        var tasks = plan.checklist_tasks || [];
        var cMetrics = (plan.workspace_metrics && plan.workspace_metrics.checklist) || {};
        var resources = (plan.workhorse_output && plan.workhorse_output.resource_requirements) || [];

        var progressBarWrap = createEl("div", "workspace-checklist-summary");
        progressBarWrap.appendChild(
          createEl(
            "div",
            "workspace-checklist-stats",
            "Progress: " + (cMetrics.completion_percent || 0) + "% · Done: " + (cMetrics.completed || 0) + " · Todo: " + (cMetrics.pending || 0) + " · Blocked: " + (cMetrics.blocked || 0) + " · Overdue: " + (cMetrics.overdue || 0)
          )
        );
        var addTaskBtn = createEl("button", "btn btn-secondary btn-sm", "+ Add Task");
        addTaskBtn.type = "button";
        progressBarWrap.appendChild(addTaskBtn);
        checklistPane.appendChild(progressBarWrap);

        var taskFormWrap = createEl("div", "workspace-inline-form is-hidden");
        checklistPane.appendChild(taskFormWrap);

        function openTaskForm(editIdx, existing) {
          taskFormWrap.textContent = "";
          taskFormWrap.classList.remove("is-hidden");
          taskFormWrap.appendChild(createEl("h4", "", existing ? "Edit Task" : "New Checklist Task"));
          var grid = createEl("div", "form-grid-2");
          function makeTInput(labelText, type, val) {
            var wrap = createEl("div", "form-group");
            wrap.appendChild(createEl("label", "form-label", labelText));
            var inp = document.createElement("input");
            inp.type = type;
            inp.className = "form-input";
            inp.value = val !== undefined && val !== null ? String(val) : "";
            wrap.appendChild(inp);
            grid.appendChild(wrap);
            return inp;
          }
          var inpTitle = makeTInput("Task Title", "text", existing && existing.title);
          var inpCat = makeTInput("Category", "text", (existing && existing.category) || "Operations");
          var inpDue = makeTInput("Due Days Before Event", "number", existing ? existing.due_days_before_event : 7);
          var inpRole = makeTInput("Assigned Role", "text", (existing && existing.assigned_role) || "Organizer");

          var prioWrap = createEl("div", "form-group");
          prioWrap.appendChild(createEl("label", "form-label", "Priority"));
          var selPrio = document.createElement("select");
          selPrio.className = "form-select";
          ["critical", "high", "medium", "low"].forEach(function (p) {
            var o = document.createElement("option");
            o.value = p;
            o.textContent = p.toUpperCase();
            if (((existing && existing.priority) || "medium") === p) o.selected = true;
            selPrio.appendChild(o);
          });
          prioWrap.appendChild(selPrio);
          grid.appendChild(prioWrap);

          var inpNotes = makeTInput("Notes", "text", existing && existing.notes);
          taskFormWrap.appendChild(grid);

          var btnRow = createEl("div", "workspace-form-actions");
          var cancelBtn = createEl("button", "btn btn-outline btn-sm", "Cancel");
          cancelBtn.type = "button";
          cancelBtn.addEventListener("click", function () { taskFormWrap.classList.add("is-hidden"); });
          var saveBtn = createEl("button", "btn btn-primary btn-sm", existing ? "Save Task" : "Add Task");
          saveBtn.type = "button";
          saveBtn.addEventListener("click", function () {
            saveBtn.disabled = true;
            var url = plansUrl + "/" + plan.id + "/checklist" + (existing ? "/" + editIdx : "");
            mutateWorkspace(url, existing ? "PATCH" : "POST", {
              title: inpTitle.value,
              category: inpCat.value,
              priority: selPrio.value,
              due_days_before_event: Number(inpDue.value),
              assigned_role: inpRole.value,
              status: (existing && existing.status) || "todo",
              notes: inpNotes.value,
              expected_updated_at: plan.updated_at
            }, function () { saveBtn.disabled = false; });
          });
          btnRow.appendChild(cancelBtn);
          btnRow.appendChild(saveBtn);
          taskFormWrap.appendChild(btnRow);
        }
        addTaskBtn.addEventListener("click", function () { openTaskForm(null, null); });

        var cGrid = createEl("div", "ai-outputs-grid");
        var tBox = createEl("div", "ai-output-box");
        tBox.appendChild(createEl("h4", "", "Action Checklist (" + tasks.length + ")"));
        var tList = createEl("ul", "ai-checklist");
        tasks.forEach(function (t, idx) {
          var li = document.createElement("li");
          var row = createEl("div", "ai-checklist-row");
          row.appendChild(createEl("strong", "", t.title));
          var ctrl = createEl("div", "workspace-row-actions");
          var selSt = document.createElement("select");
          selSt.className = "form-select form-select-compact";
          [["todo", "Todo"], ["done", "Done"], ["blocked", "Blocked"]].forEach(function (pair) {
            var o = document.createElement("option");
            o.value = pair[0];
            o.textContent = pair[1];
            if ((t.status || "todo") === pair[0]) o.selected = true;
            selSt.appendChild(o);
          });
          selSt.addEventListener("change", function () {
            mutateWorkspace(plansUrl + "/" + plan.id + "/checklist/" + idx + "/status", "PATCH", {
              status: selSt.value,
              expected_updated_at: plan.updated_at
            });
          });
          var editTBtn = createEl("button", "btn btn-outline btn-xs", "Edit");
          editTBtn.type = "button";
          editTBtn.addEventListener("click", function () { openTaskForm(idx, t); });
          ctrl.appendChild(selSt);
          ctrl.appendChild(editTBtn);
          row.appendChild(ctrl);
          li.appendChild(row);
          li.appendChild(createEl("p", "ai-checklist-meta", String(t.priority || "medium").toUpperCase() + " · " + t.category + " · Due " + t.due_days_before_event + "d before event · " + t.assigned_role));
          tList.appendChild(li);
        });
        tBox.appendChild(tList);

        var rBox = createEl("div", "ai-output-box");
        rBox.appendChild(createEl("h4", "", "Resource Requirements (" + resources.length + ")"));
        var rList = createEl("ul", "ai-checklist");
        resources.forEach(function (r) {
          var li = document.createElement("li");
          var row = createEl("div", "ai-checklist-row");
          row.appendChild(createEl("strong", "", r.name));
          row.appendChild(createEl("span", "badge badge-neutral", r.quantity + " " + r.unit));
          li.appendChild(row);
          li.appendChild(createEl("p", "ai-checklist-meta", r.category + (r.notes ? " · " + r.notes : "")));
          rList.appendChild(li);
        });
        rBox.appendChild(rList);

        cGrid.appendChild(tBox);
        cGrid.appendChild(rBox);
        checklistPane.appendChild(cGrid);
      }

      if (reviewPane) {
        reviewPane.textContent = "";
        var rev = plan.devils_advocate_output || {};
        var hdr = createEl("div", "ai-review-header");
        var pStatus = createEl("p", "", "Review Status: ");
        pStatus.appendChild(createEl("span", "badge badge-warning", String(rev.review_status || "needs_revision").replace(/_/g, " ")));
        hdr.appendChild(pStatus);
        hdr.appendChild(createEl("p", "", "Next Step: Confirm flagged capacity and vendor pricing items before final sign-off."));
        reviewPane.appendChild(hdr);

        var issues = plan.review_issues || [];
        if (issues.length) {
          var issueList = createEl("div", "ai-issue-list");
          issues.forEach(function (issue) {
            var card = createEl("article", "ai-issue-card");
            card.setAttribute("data-severity", issue.severity || "medium");
            var top = createEl("div", "ai-issue-top");
            top.appendChild(createEl("strong", "", issue.title));
            var sevClass = (issue.severity === "critical" || issue.severity === "high") ? "badge-error" : (issue.severity === "medium" ? "badge-warning" : "badge-neutral");
            top.appendChild(createEl("span", "badge " + sevClass, String(issue.severity || "").toUpperCase() + " · " + issue.category));
            card.appendChild(top);
            card.appendChild(createEl("p", "", issue.explanation));
            card.appendChild(createEl("p", "ai-issue-fix", "Suggested action: " + issue.recommended_correction));
            issueList.appendChild(card);
          });
          reviewPane.appendChild(issueList);
        } else {
          reviewPane.appendChild(createEl("p", "card-subtitle", "No issues flagged in this plan draft."));
        }

        var resolvedIssues = (latestRunSnapshot && latestRunSnapshot.correction_summary && latestRunSnapshot.correction_summary.resolved_issues) || [];
        if (resolvedIssues.length) {
          var resBox = createEl("div", "ai-output-box");
          resBox.style.marginTop = "1rem";
          resBox.appendChild(createEl("h4", "", "Resolved During Correction (" + resolvedIssues.length + ")"));
          var resList = createEl("div", "ai-issue-list");
          resolvedIssues.forEach(function (item) {
            var rCard = createEl("article", "ai-issue-card");
            rCard.setAttribute("data-severity", "resolved");
            var rTop = createEl("div", "ai-issue-top");
            rTop.appendChild(createEl("strong", "", item.title || item.code || "Issue"));
            rTop.appendChild(createEl("span", "badge badge-success", "Resolved"));
            rCard.appendChild(rTop);
            if (item.explanation) rCard.appendChild(createEl("p", "", item.explanation));
            resList.appendChild(rCard);
          });
          resBox.appendChild(resList);
          reviewPane.appendChild(resBox);
        }

        if (Array.isArray(rev.non_blocking_suggestions) && rev.non_blocking_suggestions.length) {
          var sugBox = createEl("div", "ai-output-box");
          sugBox.style.marginTop = "1rem";
          sugBox.appendChild(createEl("h4", "", "Non-Blocking Suggestions (" + rev.non_blocking_suggestions.length + ")"));
          var sugUl = document.createElement("ul");
          rev.non_blocking_suggestions.forEach(function (s) { sugUl.appendChild(createEl("li", "", s)); });
          sugBox.appendChild(sugUl);
          reviewPane.appendChild(sugBox);
        }

        if (Array.isArray(rev.unresolved_assumptions) && rev.unresolved_assumptions.length) {
          var unresBox = createEl("div", "ai-output-box");
          unresBox.style.marginTop = "1rem";
          unresBox.appendChild(createEl("h4", "", "Items Still Needing Confirmation"));
          var unresUl = document.createElement("ul");
          rev.unresolved_assumptions.forEach(function (u) { unresUl.appendChild(createEl("li", "", u)); });
          unresBox.appendChild(unresUl);
          reviewPane.appendChild(unresBox);
        }
      }

      var schedTab = document.querySelector('[data-studio-tab="schedule"]');
      var budgetTab = document.querySelector('[data-studio-tab="budget"]');
      var reviewTab = document.querySelector('[data-studio-tab="review"]');
      if (schedTab) schedTab.textContent = "Schedule (" + (plan.schedule_items || []).length + ")";
      if (budgetTab) budgetTab.textContent = "Budget Estimates (" + (plan.budget_items || []).length + ")";
      if (reviewTab) reviewTab.textContent = "Review & Risks (" + (plan.review_issues || []).length + ")";
    }

    function refreshHistory() {
      if (!runsUrl) return;
      fetch(runsUrl, { headers: { "Accept": "application/json" } })
        .then(function (resp) { return resp.json(); })
        .then(function (payload) {
          var historyPane = document.getElementById("ai-pane-history");
          if (!historyPane || !payload || !payload.data) return;
          var runs = payload.data.runs || [];
          historyPane.textContent = "";
          if (!runs.length) {
            var emptyH = createEl("div", "empty-state ai-empty-state");
            emptyH.appendChild(createEl("p", "", "No execution history recorded yet for this event."));
            historyPane.appendChild(emptyH);
            return;
          }
          var list = createEl("div", "ai-history-list");
          runs.forEach(function (run) {
            var item = createEl("article", "ai-history-item");
            var head = createEl("div", "ai-history-head");
            var whenText = run.created_at ? new Date(run.created_at).toLocaleString() : "Recent";
            head.appendChild(createEl("strong", "", "Planning Attempt · " + whenText));
            var bClass = run.status === "completed" ? "badge-success" : (run.status === "failed" ? "badge-error" : "badge-info");
            var statusLabel = run.status === "completed" ? "Completed" : (run.status === "failed" ? "Incomplete" : "In Progress");
            head.appendChild(createEl("span", "badge " + bClass, statusLabel));
            item.appendChild(head);
            var rSummary = run.correction_summary || {};
            var rAttempts = Number(rSummary.attempts_used || 0);
            var rMax = Number(rSummary.max_attempts || 3);
            var msg = run.status === "completed"
              ? (rAttempts > 0
                  ? "Completed with " + rAttempts + "/" + rMax + " correction attempt(s)."
                  : "Plan generated cleanly on first review.")
              : (run.error_message || "Plan generation stopped early.");
            item.appendChild(createEl("p", "ai-checklist-meta", msg));
            list.appendChild(item);
          });
          historyPane.appendChild(list);
        })
        .catch(function () {});
    }

    function refreshVersionOptions(selectedPlanId) {
      if (!plansUrl) return;
      fetch(plansUrl, { headers: { "Accept": "application/json" } })
        .then(function (resp) { return resp.json(); })
        .then(function (payload) {
          if (!payload || !payload.data) return;
          var plans = payload.data.plans || [];
          if (!versionSelect && plans.length) {
            window.location.reload();
            return;
          }
          if (!versionSelect) return;
          versionSelect.textContent = "";
          plans.forEach(function (p) {
            var opt = document.createElement("option");
            opt.value = p.id;
            opt.setAttribute("data-plan-url", plansUrl + "/" + p.id);
            opt.textContent = "Version " + p.version_number + " — " + String(p.status).replace(/_/g, " ");
            if (p.id === selectedPlanId) opt.selected = true;
            versionSelect.appendChild(opt);
          });
        })
        .catch(function () {});
    }

    triggerBtn.addEventListener("click", function () {
      if (triggerBtn.disabled || !runUrl) return;

      triggerBtn.disabled = true;
      if (spinner) spinner.classList.remove("is-hidden");
      if (labelEl) labelEl.textContent = "Generating Your Event Plan...";
      showFeedback("", false);

      setAgentBadge("mastermind", "Running", "badge-info", "Analyzing event requirements");
      setAgentBadge("workhorse", "Waiting", "badge-neutral", "Waiting for strategy");
      setAgentBadge("devils_advocate", "Waiting", "badge-neutral", "Waiting for initial plan");
      if (stageSummaryEl) stageSummaryEl.textContent = "Mastermind is analyzing your event requirements...";

      fetch(runUrl, {
        method: "POST",
        headers: {
          "Accept": "application/json",
          "Content-Type": "application/json",
          "X-CSRFToken": getCsrfToken()
        },
        body: JSON.stringify({})
      })
        .then(function (resp) {
          return resp.json().then(function (body) {
            return { ok: resp.ok, status: resp.status, body: body };
          });
        })
        .then(function (res) {
          if (res.ok && res.body && res.body.data) {
            var run = res.body.data.run;
            var plan = res.body.data.plan;
            updateAgentCardsFromRun(run, plan);
            renderPlan(plan);
            refreshHistory();
            if (plan) {
              refreshVersionOptions(plan.id);
              loadDecisionRoom(plan.id);
              var isNeedsReview = plan.status === "needs_review";
              var fbMsg = isNeedsReview
                ? "Agent Trio saved Draft Plan v" + plan.version_number + " as Needs Review. Review remaining findings below."
                : "Agent Trio completed Draft Plan v" + plan.version_number + " (Draft).";
              showFeedback(fbMsg, false);
            }
            if (labelEl) labelEl.textContent = "Refresh Event Plan";
          } else {
            var errObj = (res.body && res.body.error) || {};
            if (errObj.details && errObj.details.run) {
              updateAgentCardsFromRun(errObj.details.run, null);
            }
            refreshHistory();
            showFeedback(errObj.message || "We couldn't finish creating your plan right now. Please try again in a moment.", true);
            if (labelEl) labelEl.textContent = "Try Again";
          }
        })
        .catch(function () {
          showFeedback("Unable to reach the planning service. Please check your connection and try again.", true);
          if (labelEl) labelEl.textContent = "Try Again";
        })
        .finally(function () {
          triggerBtn.disabled = false;
          if (spinner) spinner.classList.add("is-hidden");
        });
    });

    function loadVendors() {
      var vendorsPane = document.getElementById("ai-pane-vendors");
      if (!vendorsPane || !vendorsUrl) return;
      var url = activeVendorCategory
        ? vendorsUrl + "?category=" + encodeURIComponent(activeVendorCategory)
        : vendorsUrl;
      fetch(url, { headers: { "Accept": "application/json" } })
        .then(function (resp) { return resp.json(); })
        .then(function (payload) {
          if (!payload || !payload.data) return;
          renderVendorsPane(payload.data);
        })
        .catch(function () {
          vendorsPane.textContent = "";
          vendorsPane.appendChild(createEl("div", "alert alert-error", "Unable to load vendors right now."));
        });
    }

    function renderVendorsPane(data) {
      var vendorsPane = document.getElementById("ai-pane-vendors");
      if (!vendorsPane) return;
      vendorsPane.textContent = "";

      var vendors = data.vendors || [];
      var bSummary = data.budget_summary || {};
      var comparisons = data.comparisons || [];
      var vendorTab = document.querySelector('[data-studio-tab="vendors"]');
      if (vendorTab && !activeVendorCategory) {
        vendorTab.textContent = "Vendors (" + vendors.length + ")";
      }

      // 1. Vendor Budget Commitments & Quotations Summary
      var bBar = createEl("div", "ai-budget-total-bar workspace-budget-metrics");
      bBar.appendChild(createEl("span", "", "Confirmed Commitments: " + (bSummary.currency || eventCurrency) + " " + (bSummary.confirmed_commitments_total || "0.00")));
      bBar.appendChild(createEl("span", "", "Pending Quotations: " + (bSummary.currency || eventCurrency) + " " + (bSummary.pending_quotations_total || "0.00")));
      if (Array.isArray(bSummary.categories_without_quotation) && bSummary.categories_without_quotation.length) {
        bBar.appendChild(createEl("span", "", "No Quote Yet: " + bSummary.categories_without_quotation.join(", ")));
      }
      vendorsPane.appendChild(bBar);

      if (Array.isArray(bSummary.overspent_categories) && bSummary.overspent_categories.length) {
        var overMsg = bSummary.overspent_categories.map(function (c) {
          return c.category + " (quoted/confirmed " + c.currency + " " + c.vendor_exposure + " > est " + c.currency + " " + c.estimated_amount + ")";
        }).join("; ");
        var overAlert = createEl("div", "alert alert-error workspace-alert");
        overAlert.appendChild(createEl("strong", "", "Vendor Quote Exceeds Budget Allocation: "));
        overAlert.appendChild(document.createTextNode(overMsg));
        vendorsPane.appendChild(overAlert);
      }

      // 2. Toolbar: Category Filter + Add Vendor
      var toolbar = createEl("div", "workspace-toolbar");
      var filterWrap = createEl("div", "workspace-row-actions");
      filterWrap.appendChild(createEl("label", "form-label", "Category:"));
      var catSelect = document.createElement("select");
      catSelect.className = "form-select form-select-compact";
      var allOpt = document.createElement("option");
      allOpt.value = "";
      allOpt.textContent = "All Categories";
      catSelect.appendChild(allOpt);
      comparisons.forEach(function (g) {
        var o = document.createElement("option");
        o.value = g.category;
        o.textContent = g.category + " (" + g.vendor_count + ")";
        if (activeVendorCategory.toLowerCase() === g.category.toLowerCase()) o.selected = true;
        catSelect.appendChild(o);
      });
      catSelect.addEventListener("change", function () {
        activeVendorCategory = catSelect.value;
        loadVendors();
      });
      filterWrap.appendChild(catSelect);
      toolbar.appendChild(filterWrap);

      var addVendorBtn = createEl("button", "btn btn-secondary btn-sm", "+ Add Vendor");
      addVendorBtn.type = "button";
      var extractQuoteBtn = createEl("button", "btn btn-outline btn-sm", "Extract Quote (AI)");
      extractQuoteBtn.type = "button";
      var vToolbarActions = createEl("div", "workspace-row-actions");
      vToolbarActions.appendChild(extractQuoteBtn);
      vToolbarActions.appendChild(addVendorBtn);
      toolbar.appendChild(vToolbarActions);
      vendorsPane.appendChild(toolbar);

      // 3a. Inline AI Quote Extraction Panel
      var quoteWrap = createEl("div", "workspace-inline-form is-hidden");
      vendorsPane.appendChild(quoteWrap);

      function openQuoteExtractor() {
        quoteWrap.textContent = "";
        quoteWrap.classList.remove("is-hidden");
        quoteWrap.appendChild(createEl("h4", "", "Extract Vendor Quote (AI-Assisted)"));
        quoteWrap.appendChild(createEl("p", "ai-checklist-meta", "Upload a .txt, .md, or .csv quote (max 512 KB) or paste quote text below. Extracted fields are unverified until you review and save."));

        var fileGrp = createEl("div", "form-group");
        var fileLbl = createEl("label", "form-label", "Quote file (.txt, .md, .csv)");
        var fileInp = document.createElement("input");
        fileInp.type = "file";
        fileInp.accept = ".txt,.md,.csv";
        fileInp.className = "form-input";
        fileGrp.appendChild(fileLbl);
        fileGrp.appendChild(fileInp);
        quoteWrap.appendChild(fileGrp);

        var textGrp = createEl("div", "form-group");
        var textLbl = createEl("label", "form-label", "Or paste quote text");
        var textInp = document.createElement("textarea");
        textInp.rows = 4;
        textInp.className = "form-textarea";
        textInp.placeholder = "Paste vendor quote, pricing, inclusions, and cancellation terms...";
        textGrp.appendChild(textLbl);
        textGrp.appendChild(textInp);
        quoteWrap.appendChild(textGrp);

        var previewBox = createEl("div", "ai-output-box is-hidden");
        previewBox.style.marginTop = "0.75rem";
        quoteWrap.appendChild(previewBox);

        var qBtns = createEl("div", "workspace-form-actions");
        var qCloseBtn = createEl("button", "btn btn-outline btn-sm", "Close");
        qCloseBtn.type = "button";
        qCloseBtn.addEventListener("click", function () { quoteWrap.classList.add("is-hidden"); });
        var qRunBtn = createEl("button", "btn btn-primary btn-sm", "Extract Details");
        qRunBtn.type = "button";
        qRunBtn.addEventListener("click", function () {
          var selectedFile = fileInp.files && fileInp.files[0];
          var rawText = (textInp.value || "").trim();
          var fetchOpts = null;
          if (selectedFile) {
            var ext = (selectedFile.name.split(".").pop() || "").toLowerCase();
            if (["txt", "md", "csv"].indexOf(ext) === -1) {
              showFeedback("Only .txt, .md, and .csv quote files are supported.", true);
              return;
            }
            if (selectedFile.size > 524288) {
              showFeedback("Quote file exceeds the 512 KB limit.", true);
              return;
            }
            var fd = new FormData();
            fd.append("quote_file", selectedFile);
            fetchOpts = {
              method: "POST",
              headers: { "Accept": "application/json", "X-CSRFToken": getCsrfToken() },
              body: fd
            };
          } else if (rawText.length >= 10) {
            fetchOpts = {
              method: "POST",
              headers: { "Accept": "application/json", "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
              body: JSON.stringify({ quote_text: rawText })
            };
          } else {
            showFeedback("Please select a quote file or paste at least 10 characters.", true);
            return;
          }

          qRunBtn.disabled = true;
          fetch(vendorsUrl + "/extract-quote", fetchOpts)
            .then(function (r) { return r.json().then(function (b) { return { ok: r.ok, body: b }; }); })
            .then(function (res) {
              if (!res.ok) {
                showFeedback((res.body && res.body.error && res.body.error.message) || "Quote extraction failed.", true);
                return;
              }
              var ex = res.body && res.body.data && res.body.data.extracted_quote;
              if (!ex) return;
              previewBox.textContent = "";
              previewBox.classList.remove("is-hidden");
              var hdr = createEl("div", "ai-checklist-row");
              hdr.appendChild(createEl("strong", "", (ex.vendor_name || "Extracted Vendor") + " (" + (ex.category || "General") + ")"));
              hdr.appendChild(createEl("span", "badge badge-warning", "Unverified AI Extraction · " + String(ex.confidence || "medium").toUpperCase()));
              previewBox.appendChild(hdr);
              if (ex.quoted_price !== null && ex.quoted_price !== undefined) {
                previewBox.appendChild(createEl("p", "", "Quoted Price: " + (ex.currency || eventCurrency) + " " + ex.quoted_price));
              }
              if (Array.isArray(ex.included_services) && ex.included_services.length) {
                previewBox.appendChild(createEl("p", "ai-checklist-meta", "Included: " + ex.included_services.join(", ")));
              }
              if (Array.isArray(ex.excluded_services) && ex.excluded_services.length) {
                previewBox.appendChild(createEl("p", "ai-checklist-meta", "Excluded: " + ex.excluded_services.join(", ")));
              }
              if (ex.cancellation_terms) {
                previewBox.appendChild(createEl("p", "ai-checklist-meta", "Cancellation: " + ex.cancellation_terms));
              }
              if (ex.additional_fees) {
                previewBox.appendChild(createEl("p", "ai-checklist-meta", "Additional Fees: " + ex.additional_fees));
              }
              var saveExtBtn = createEl("button", "btn btn-secondary btn-xs", "Save as Vendor (Unverified)");
              saveExtBtn.type = "button";
              saveExtBtn.style.marginTop = "0.5rem";
              saveExtBtn.addEventListener("click", function () {
                saveExtBtn.disabled = true;
                var newVendorPayload = {
                  name: ex.vendor_name || "Extracted Vendor",
                  category: ex.category || "General",
                  currency: (ex.currency || eventCurrency || "INR").toUpperCase(),
                  booking_status: ex.quoted_price !== null && ex.quoted_price !== undefined ? "quotation_received" : "contacted",
                  notes: [ex.cancellation_terms ? ("Cancellation: " + ex.cancellation_terms) : "", ex.additional_fees ? ("Fees: " + ex.additional_fees) : ""].filter(Boolean).join(" | ")
                };
                if (ex.quoted_price !== null && ex.quoted_price !== undefined) {
                  newVendorPayload.quoted_price = String(ex.quoted_price);
                }
                fetch(vendorsUrl, {
                  method: "POST",
                  headers: { "Accept": "application/json", "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
                  body: JSON.stringify(newVendorPayload)
                })
                  .then(function (vr) { return vr.json().then(function (vb) { return { ok: vr.ok, body: vb }; }); })
                  .then(function (vres) {
                    if (vres.ok) {
                      showFeedback("Vendor saved from quote extraction (unverified).", false);
                      loadVendors();
                    } else {
                      showFeedback((vres.body && vres.body.error && vres.body.error.message) || "Could not save extracted vendor.", true);
                    }
                  })
                  .finally(function () { saveExtBtn.disabled = false; });
              });
              previewBox.appendChild(saveExtBtn);
            })
            .catch(function () { showFeedback("Network error extracting quote.", true); })
            .finally(function () { qRunBtn.disabled = false; });
        });
        qBtns.appendChild(qCloseBtn);
        qBtns.appendChild(qRunBtn);
        quoteWrap.appendChild(qBtns);
      }
      extractQuoteBtn.addEventListener("click", openQuoteExtractor);

      // 3. Inline Add/Edit Vendor Form
      var vFormWrap = createEl("div", "workspace-inline-form is-hidden");
      vendorsPane.appendChild(vFormWrap);

      function openVendorForm(existing) {
        vFormWrap.textContent = "";
        vFormWrap.classList.remove("is-hidden");
        vFormWrap.appendChild(createEl("h4", "", existing ? "Edit Vendor: " + existing.name : "Add New Vendor"));
        var grid = createEl("div", "form-grid-2");
        function makeVInput(labelText, type, val, placeholder) {
          var wrap = createEl("div", "form-group");
          wrap.appendChild(createEl("label", "form-label", labelText));
          var inp = document.createElement("input");
          inp.type = type;
          inp.className = "form-input";
          if (type === "number") { inp.step = "0.01"; inp.min = "0"; }
          inp.value = val !== undefined && val !== null ? String(val) : "";
          if (placeholder) inp.placeholder = placeholder;
          wrap.appendChild(inp);
          grid.appendChild(wrap);
          return inp;
        }
        var inpName = makeVInput("Vendor Name *", "text", existing && existing.name, "Royal Catering Co.");
        var inpCat = makeVInput("Category *", "text", existing && existing.category, "Catering");
        var inpPerson = makeVInput("Contact Person", "text", existing && existing.contact_person, "Anita Sharma");
        var inpEmail = makeVInput("Email", "email", existing && existing.email, "quotes@vendor.example");
        var inpPhone = makeVInput("Phone", "text", existing && existing.phone, "+91-9876543210");
        var inpPrice = makeVInput("Quoted Price", "number", existing && existing.quoted_price, "2500.00");
        var inpCurr = makeVInput("Currency", "text", (existing && existing.currency) || eventCurrency, eventCurrency);
        inpCurr.maxLength = 3;
        var inpBudgetCat = makeVInput("Linked Budget Category", "text", existing && existing.budget_category, "Catering & Hospitality");

        var stWrap = createEl("div", "form-group");
        stWrap.appendChild(createEl("label", "form-label", "Booking Status"));
        var selStatus = document.createElement("select");
        selStatus.className = "form-select";
        [
          ["not_contacted", "Not Contacted"],
          ["contacted", "Contacted"],
          ["quotation_received", "Quotation Received"],
          ["confirmed", "Confirmed"],
          ["cancelled", "Cancelled"]
        ].forEach(function (pair) {
          var o = document.createElement("option");
          o.value = pair[0];
          o.textContent = pair[1];
          if (((existing && existing.booking_status) || "not_contacted") === pair[0]) o.selected = true;
          selStatus.appendChild(o);
        });
        stWrap.appendChild(selStatus);
        grid.appendChild(stWrap);

        var inpNotes = makeVInput("Notes", "text", existing && existing.notes, "Menu options, deposit terms, etc.");
        vFormWrap.appendChild(grid);

        var btnRow = createEl("div", "workspace-form-actions");
        var cancelBtn = createEl("button", "btn btn-outline btn-sm", "Cancel");
        cancelBtn.type = "button";
        cancelBtn.addEventListener("click", function () { vFormWrap.classList.add("is-hidden"); });
        var saveBtn = createEl("button", "btn btn-primary btn-sm", existing ? "Save Vendor" : "Create Vendor");
        saveBtn.type = "button";
        saveBtn.addEventListener("click", function () {
          saveBtn.disabled = true;
          var payload = {
            name: inpName.value,
            category: inpCat.value,
            contact_person: inpPerson.value || null,
            email: inpEmail.value || null,
            phone: inpPhone.value || null,
            currency: (inpCurr.value || eventCurrency).toUpperCase(),
            budget_category: inpBudgetCat.value || null,
            booking_status: selStatus.value,
            notes: inpNotes.value || ""
          };
          if (inpPrice.value.trim() !== "") {
            payload.quoted_price = inpPrice.value.trim();
          } else if (existing) {
            payload.clear_quoted_price = true;
          }
          var targetUrl = existing ? (vendorsUrl + "/" + existing.id) : vendorsUrl;
          fetch(targetUrl, {
            method: existing ? "PATCH" : "POST",
            headers: {
              "Accept": "application/json",
              "Content-Type": "application/json",
              "X-CSRFToken": getCsrfToken()
            },
            body: JSON.stringify(payload)
          })
            .then(function (r) { return r.json().then(function (b) { return { ok: r.ok, body: b }; }); })
            .then(function (res) {
              if (res.ok) {
                showFeedback(existing ? "Vendor updated." : "Vendor added.", false);
                loadVendors();
              } else {
                showFeedback((res.body && res.body.error && res.body.error.message) || "Could not save vendor.", true);
              }
            })
            .catch(function () { showFeedback("Network error saving vendor.", true); })
            .finally(function () { saveBtn.disabled = false; });
        });
        btnRow.appendChild(cancelBtn);
        btnRow.appendChild(saveBtn);
        vFormWrap.appendChild(btnRow);
      }
      addVendorBtn.addEventListener("click", function () { openVendorForm(null); });

      // 4. Vendor List Table
      if (!vendors.length) {
        var emptyV = createEl("div", "empty-state ai-empty-state");
        emptyV.appendChild(createEl("p", "", "No vendors recorded yet. Add vendors to track real quotations and booking confirmations."));
        vendorsPane.appendChild(emptyV);
      } else {
        var vWrap = createEl("div", "ai-table-wrap");
        var vTable = createEl("table", "ai-table");
        var vHead = document.createElement("thead");
        var vHeadRow = document.createElement("tr");
        ["Vendor", "Category", "Quotation", "Status", "Contact", "Actions"].forEach(function (col) {
          vHeadRow.appendChild(createEl("th", "", col));
        });
        vHead.appendChild(vHeadRow);
        vTable.appendChild(vHead);
        var vBody = document.createElement("tbody");

        vendors.forEach(function (v) {
          var tr = document.createElement("tr");
          var tdName = document.createElement("td");
          tdName.appendChild(createEl("strong", "", v.name));
          if (v.budget_category) {
            tdName.appendChild(createEl("div", "ai-checklist-meta", "Budget: " + v.budget_category));
          }
          if (v.notes) {
            tdName.appendChild(createEl("div", "ai-checklist-meta", v.notes));
          }
          if (v.quote_verified) {
            tdName.appendChild(createEl("span", "badge badge-success", "Verified Quote"));
          }
          if (Array.isArray(v.decision_history) && v.decision_history.length) {
            var lastDec = v.decision_history[v.decision_history.length - 1];
            tdName.appendChild(createEl("div", "ai-checklist-meta", "Last decision: " + String(lastDec.action || "").replace(/_/g, " ") + " (" + String(lastDec.decided_at || "").slice(0, 10) + ")"));
          }
          tr.appendChild(tdName);
          tr.appendChild(createEl("td", "", v.category));
          tr.appendChild(createEl("td", "tabular-nums", v.quoted_price !== null ? (v.currency + " " + v.quoted_price) : "No quote"));

          var tdSt = document.createElement("td");
          var selSt = document.createElement("select");
          selSt.className = "form-select form-select-compact";
          [
            ["not_contacted", "Not Contacted"],
            ["contacted", "Contacted"],
            ["quotation_received", "Quotation Received"],
            ["confirmed", "Confirmed"],
            ["cancelled", "Cancelled"]
          ].forEach(function (pair) {
            var o = document.createElement("option");
            o.value = pair[0];
            o.textContent = pair[1];
            if (v.booking_status === pair[0]) o.selected = true;
            selSt.appendChild(o);
          });
          selSt.addEventListener("change", function () {
            fetch(vendorsUrl + "/" + v.id + "/status", {
              method: "PATCH",
              headers: {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-CSRFToken": getCsrfToken()
              },
              body: JSON.stringify({ booking_status: selSt.value })
            }).then(function () { loadVendors(); });
          });
          tdSt.appendChild(selSt);
          tr.appendChild(tdSt);

          var contactParts = [v.contact_person, v.email, v.phone].filter(Boolean);
          tr.appendChild(createEl("td", "", contactParts.length ? contactParts.join(" · ") : "—"));

          var tdAct = createEl("td", "workspace-row-actions");
          function sendVendorDecision(actionName) {
            fetch(vendorsUrl + "/" + v.id + "/decision", {
              method: "POST",
              headers: { "Accept": "application/json", "Content-Type": "application/json", "X-CSRFToken": getCsrfToken() },
              body: JSON.stringify({ action: actionName })
            })
              .then(function (r) { return r.json().then(function (b) { return { ok: r.ok, body: b }; }); })
              .then(function (res) {
                if (res.ok) {
                  showFeedback("Vendor decision recorded: " + actionName.replace(/_/g, " ") + ".", false);
                  loadVendors();
                } else {
                  showFeedback((res.body && res.body.error && res.body.error.message) || "Decision failed.", true);
                }
              });
          }
          var acceptVBtn = createEl("button", "btn btn-primary btn-xs", "Accept");
          acceptVBtn.type = "button";
          acceptVBtn.addEventListener("click", function () { sendVendorDecision("accept"); });
          var rejectVBtn = createEl("button", "btn btn-outline btn-xs", "Reject");
          rejectVBtn.type = "button";
          rejectVBtn.addEventListener("click", function () { sendVendorDecision("reject"); });
          var verifyVBtn = createEl("button", "btn btn-outline btn-xs", "Verify Quote");
          verifyVBtn.type = "button";
          verifyVBtn.addEventListener("click", function () { sendVendorDecision("verify_quote"); });
          var editVBtn = createEl("button", "btn btn-secondary btn-xs", "Edit");
          editVBtn.type = "button";
          editVBtn.addEventListener("click", function () { openVendorForm(v); });
          var delVBtn = createEl("button", "btn btn-danger btn-xs", "Delete");
          delVBtn.type = "button";
          delVBtn.addEventListener("click", function () {
            if (!window.confirm("Delete vendor '" + v.name + "'?")) return;
            fetch(vendorsUrl + "/" + v.id, {
              method: "DELETE",
              headers: { "Accept": "application/json", "X-CSRFToken": getCsrfToken() }
            }).then(function () {
              showFeedback("Vendor deleted.", false);
              loadVendors();
            });
          });
          tdAct.appendChild(acceptVBtn);
          tdAct.appendChild(rejectVBtn);
          if (!v.quote_verified) tdAct.appendChild(verifyVBtn);
          tdAct.appendChild(editVBtn);
          tdAct.appendChild(delVBtn);
          tr.appendChild(tdAct);
          vBody.appendChild(tr);
        });
        vTable.appendChild(vBody);
        vWrap.appendChild(vTable);
        vendorsPane.appendChild(vWrap);
      }

      // 5. Same-Category Vendor Comparison
      var multiGroups = comparisons.filter(function (g) { return g.vendor_count > 1; });
      if (multiGroups.length) {
        var compSection = createEl("div", "ai-output-box");
        compSection.style.marginTop = "1rem";
        compSection.appendChild(createEl("h4", "", "Same-Category Vendor Comparison"));
        multiGroups.forEach(function (g) {
          var sub = createEl("p", "ai-checklist-meta", g.category + (g.has_mixed_currencies ? " (Multiple currencies — shown separately)" : ""));
          compSection.appendChild(sub);
          var cList = createEl("ul", "ai-checklist");
          g.vendors.forEach(function (cv) {
            var li = document.createElement("li");
            var row = createEl("div", "ai-checklist-row");
            row.appendChild(createEl("strong", "", cv.name));
            row.appendChild(createEl("span", "badge badge-neutral", cv.quoted_price !== null ? (cv.currency + " " + cv.quoted_price) : "No quote"));
            li.appendChild(row);
            li.appendChild(createEl("p", "ai-checklist-meta", String(cv.booking_status || "").replace(/_/g, " ") + (cv.notes ? " · " + cv.notes : "")));
            cList.appendChild(li);
          });
          compSection.appendChild(cList);
        });
        vendorsPane.appendChild(compSection);
      }
    }

    if (vendorsUrl) {
      loadVendors();
    }

    function initAssistant() {
      var msgContainer = document.getElementById("assistant-messages");
      var inp = document.getElementById("assistant-input");
      var sendBtn = document.getElementById("assistant-send-btn");
      var spinnerEl = document.getElementById("assistant-spinner");
      var sendLabel = document.getElementById("assistant-send-label");
      var clearBtn = document.getElementById("assistant-clear-btn");
      var errEl = document.getElementById("assistant-error");
      if (!assistantUrl || !msgContainer || !inp || !sendBtn) return;

      function showAssistantError(msg) {
        if (!errEl) return;
        if (!msg) {
          errEl.classList.add("is-hidden");
          errEl.textContent = "";
        } else {
          errEl.textContent = msg;
          errEl.classList.remove("is-hidden");
        }
      }

      function renderMessages(messages) {
        msgContainer.textContent = "";
        if (!messages || !messages.length) {
          var empty = createEl("div", "empty-state ai-empty-state");
          empty.appendChild(createEl("p", "", "Ask a question below or pick an example prompt to inspect your event's schedule, budget, checklist, vendors, and review risks."));
          msgContainer.appendChild(empty);
          return;
        }
        messages.forEach(function (m) {
          var bubble = createEl("article", "assistant-msg assistant-msg--" + (m.role === "user" ? "user" : "ai"));
          var head = createEl("div", "assistant-msg-head");
          head.appendChild(createEl("strong", "", m.role === "user" ? "You" : "Agent Trio Assistant"));
          if (m.role === "assistant" && m.response_type) {
            head.appendChild(createEl("span", "badge badge-neutral", String(m.response_type).replace(/_/g, " ")));
          }
          bubble.appendChild(head);
          bubble.appendChild(createEl("p", "assistant-msg-body", m.content || ""));

          if (Array.isArray(m.data_references) && m.data_references.length) {
            bubble.appendChild(createEl("p", "ai-checklist-meta", "Data referenced: " + m.data_references.join(" · ")));
          }
          if (Array.isArray(m.assumptions) && m.assumptions.length) {
            bubble.appendChild(createEl("p", "ai-checklist-meta", "Assumptions: " + m.assumptions.join("; ")));
          }

          if (m.proposed_action && typeof m.proposed_action === "object") {
            var prop = m.proposed_action;
            var pBox = createEl("div", "assistant-proposal-box");
            pBox.appendChild(createEl("strong", "", "Proposed Change: " + (prop.summary || "")));
            pBox.appendChild(createEl("p", "ai-checklist-meta", "Old: " + (prop.old_value || "—") + " → Proposed: " + (prop.proposed_value || "—")));
            pBox.appendChild(createEl("p", "ai-checklist-meta", "Impact: " + (prop.consequences || "")));
            if (prop.status === "pending") {
              var confirmBtn = createEl("button", "btn btn-primary btn-xs", "Confirm & Apply");
              confirmBtn.type = "button";
              confirmBtn.addEventListener("click", function () {
                confirmBtn.disabled = true;
                var baseUrl = assistantUrl.replace(/\/messages$/, "");
                fetch(baseUrl + "/proposals/" + m.id + "/confirm", {
                  method: "POST",
                  headers: {
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "X-CSRFToken": getCsrfToken()
                  },
                  body: JSON.stringify({})
                })
                  .then(function (r) { return r.json().then(function (b) { return { ok: r.ok, body: b }; }); })
                  .then(function (res) {
                    if (res.ok && res.body && res.body.data) {
                      if (res.body.data.plan) renderPlan(res.body.data.plan);
                      loadAssistantMessages();
                    } else {
                      showAssistantError((res.body && res.body.error && res.body.error.message) || "Unable to apply proposal.");
                      confirmBtn.disabled = false;
                    }
                  })
                  .catch(function () {
                    showAssistantError("Network error while confirming proposal.");
                    confirmBtn.disabled = false;
                  });
              });
              pBox.appendChild(confirmBtn);
            } else {
              pBox.appendChild(createEl("span", "badge badge-success", String(prop.status || "applied").toUpperCase()));
            }
            bubble.appendChild(pBox);
          }

          msgContainer.appendChild(bubble);
        });
        msgContainer.scrollTop = msgContainer.scrollHeight;
      }

      function loadAssistantMessages() {
        fetch(assistantUrl, { headers: { "Accept": "application/json" } })
          .then(function (r) { return r.json(); })
          .then(function (payload) {
            if (payload && payload.data) renderMessages(payload.data.messages || []);
          })
          .catch(function () {});
      }

      function sendQuestion(text) {
        var cleaned = (text || "").trim();
        if (cleaned.length < 2) {
          showAssistantError("Please enter at least 2 characters.");
          return;
        }
        showAssistantError("");
        sendBtn.disabled = true;
        if (spinnerEl) spinnerEl.classList.remove("is-hidden");
        if (sendLabel) sendLabel.textContent = "Thinking...";

        fetch(assistantUrl, {
          method: "POST",
          headers: {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-CSRFToken": getCsrfToken()
          },
          body: JSON.stringify({ message: cleaned })
        })
          .then(function (r) { return r.json().then(function (b) { return { ok: r.ok, body: b }; }); })
          .then(function (res) {
            if (res.ok) {
              inp.value = "";
              loadAssistantMessages();
            } else {
              showAssistantError((res.body && res.body.error && res.body.error.message) || "Assistant could not answer right now.");
            }
          })
          .catch(function () {
            showAssistantError("Unable to reach the assistant service.");
          })
          .finally(function () {
            sendBtn.disabled = false;
            if (spinnerEl) spinnerEl.classList.add("is-hidden");
            if (sendLabel) sendLabel.textContent = "Ask";
          });
      }

      sendBtn.addEventListener("click", function () { sendQuestion(inp.value); });
      inp.addEventListener("keydown", function (e) {
        if (e.key === "Enter") {
          e.preventDefault();
          sendQuestion(inp.value);
        }
      });

      document.querySelectorAll("[data-assistant-prompt]").forEach(function (pBtn) {
        pBtn.addEventListener("click", function () {
          inp.value = pBtn.getAttribute("data-assistant-prompt") || "";
          sendQuestion(inp.value);
        });
      });

      if (clearBtn) {
        clearBtn.addEventListener("click", function () {
          if (!window.confirm("Clear assistant conversation history for this event?")) return;
          fetch(assistantUrl, {
            method: "DELETE",
            headers: { "Accept": "application/json", "X-CSRFToken": getCsrfToken() }
          }).then(function () { loadAssistantMessages(); });
        });
      }

      loadAssistantMessages();
    }

    initAssistant();

    function loadDecisionRoom(planId) {
      var drPane = document.getElementById("ai-pane-decision-room");
      if (!drPane || !decisionRoomUrl) return;
      var url = planId ? (decisionRoomUrl + "?plan_id=" + encodeURIComponent(planId)) : decisionRoomUrl;
      fetch(url, { headers: { "Accept": "application/json" } })
        .then(function (r) { return r.json(); })
        .then(function (payload) {
          if (payload && payload.data && payload.data.decision_room) {
            renderDecisionRoom(payload.data.decision_room);
          }
        })
        .catch(function () {});
    }

    function renderDecisionRoom(dr) {
      var drPane = document.getElementById("ai-pane-decision-room");
      if (!drPane) return;
      drPane.textContent = "";

      if (!dr.run_id && !dr.plan_id) {
        var emptyDr = createEl("div", "empty-state ai-empty-state");
        emptyDr.appendChild(createEl("p", "", "No AI planning run recorded yet. Generate an Event Plan to open the Decision Room."));
        drPane.appendChild(emptyDr);
        return;
      }

      // 1. Final Validation & Transparency Banner
      var fv = dr.final_validation || {};
      var fvBox = createEl("div", "ai-output-box");
      fvBox.appendChild(createEl("h4", "", "Final Validation & Review Status"));
      var fvLine = createEl("p", "", "Plan Status: " + String(fv.plan_status || "draft").replace(/_/g, " ").toUpperCase() + " · AI Verified: " + (fv.ai_verified ? "Yes" : "No") + " · Human Verification Required: " + (fv.human_verification_required ? "Yes" : "No"));
      fvBox.appendChild(fvLine);
      fvBox.appendChild(createEl("p", "ai-checklist-meta", "Corrections used: " + (fv.attempts_used || 0) + "/" + (fv.max_attempts || 3) + " · Resolved: " + (fv.resolved_count || 0) + " · Unresolved blockers: " + (fv.unresolved_blockers_count || 0)));
      fvBox.appendChild(createEl("p", "ai-checklist-meta", "Note: Passing deterministic checks does not verify real-world vendor availability, venue capacity certificates, or market quotes."));
      drPane.appendChild(fvBox);

      // 2. Execution Timeline (Mastermind -> Initial Workhorse -> Corrections -> Devil's Advocate)
      var tlGrid = createEl("div", "ai-outputs-grid");
      tlGrid.style.marginTop = "1rem";

      var mBox = createEl("div", "ai-output-box");
      mBox.appendChild(createEl("h4", "", "1. Mastermind Strategy"));
      if (dr.mastermind && dr.mastermind.event_analysis) {
        mBox.appendChild(createEl("p", "", dr.mastermind.event_analysis));
      }
      mBox.appendChild(createEl("p", "", (dr.mastermind && dr.mastermind.planning_strategy) || "No strategy recorded."));
      if (dr.mastermind && Array.isArray(dr.mastermind.task_categories)) {
        var catUl = document.createElement("ul");
        dr.mastermind.task_categories.forEach(function (c) {
          catUl.appendChild(createEl("li", "", c.name + " (" + c.priority + ", " + c.target_budget_share_percent + "%)"));
        });
        mBox.appendChild(catUl);
      }
      tlGrid.appendChild(mBox);

      var wBox = createEl("div", "ai-output-box");
      wBox.appendChild(createEl("h4", "", "2. Workhorse Execution"));
      wBox.appendChild(createEl("p", "", (dr.final_workhorse && dr.final_workhorse.plan_summary) || "No Workhorse output recorded."));
      tlGrid.appendChild(wBox);

      var dBox = createEl("div", "ai-output-box");
      dBox.appendChild(createEl("h4", "", "3. Devil's Advocate Review"));
      dBox.appendChild(createEl("p", "", (dr.devils_advocate && dr.devils_advocate.overall_assessment) || "No review recorded."));
      tlGrid.appendChild(dBox);
      drPane.appendChild(tlGrid);

      // 3. Correction Attempts Timeline
      if (Array.isArray(dr.correction_timeline) && dr.correction_timeline.length) {
        var corrBox = createEl("div", "ai-output-box");
        corrBox.style.marginTop = "1rem";
        corrBox.appendChild(createEl("h4", "", "Correction Attempts (" + dr.correction_timeline.length + ")"));
        dr.correction_timeline.forEach(function (step) {
          var card = createEl("article", "ai-history-item");
          var head = createEl("div", "ai-history-head");
          head.appendChild(createEl("strong", "", "Attempt " + step.attempt_number));
          head.appendChild(createEl("span", "badge badge-info", "Workhorse: " + step.workhorse_status + " · Reviewer: " + step.devils_advocate_status));
          card.appendChild(head);
          if (step.feedback_summary) card.appendChild(createEl("p", "ai-checklist-meta", step.feedback_summary));
          card.appendChild(createEl("p", "ai-checklist-meta", "Resolved in this attempt: " + (step.resolved_findings || []).length + " · Remaining: " + (step.remaining_findings || []).length));
          corrBox.appendChild(card);
        });
        drPane.appendChild(corrBox);
      }

      // 4. Initial vs Final Workhorse Comparison
      var comp = dr.comparison || {};
      if (comp.has_comparison) {
        var compBox = createEl("div", "ai-output-box");
        compBox.style.marginTop = "1rem";
        compBox.appendChild(createEl("h4", "", "Initial vs Final Workhorse Comparison"));
        var anyDiff = (comp.schedule_changes || []).length || (comp.budget_changes || []).length || (comp.checklist_changes || []).length;
        if (!anyDiff) {
          compBox.appendChild(createEl("p", "ai-checklist-meta", "No differences between initial and final Workhorse outputs (clean first pass)."));
        } else {
          var diffList = document.createElement("ul");
          (comp.schedule_changes || []).forEach(function (c) {
            diffList.appendChild(createEl("li", "", "[Schedule · " + c.type + "] " + c.title + ": " + c.detail));
          });
          (comp.budget_changes || []).forEach(function (c) {
            diffList.appendChild(createEl("li", "", "[Budget · " + c.type + "] " + c.category + ": " + c.detail));
          });
          (comp.checklist_changes || []).forEach(function (c) {
            diffList.appendChild(createEl("li", "", "[Checklist · " + c.type + "] " + c.title + ": " + c.detail));
          });
          compBox.appendChild(diffList);
        }
        drPane.appendChild(compBox);
      }

      // 5. Issue Explorer with Interactive Filters
      var issues = dr.issue_explorer || [];
      var expBox = createEl("div", "ai-output-box");
      expBox.style.marginTop = "1rem";
      expBox.appendChild(createEl("h4", "", "Review Issue Explorer (" + issues.length + ")"));

      var filterBar = createEl("div", "assistant-examples");
      var activeFilter = "all";
      var issueListContainer = createEl("div", "ai-issue-list");
      issueListContainer.style.marginTop = "0.75rem";

      function drawFilteredIssues() {
        issueListContainer.textContent = "";
        var filtered = issues.filter(function (i) {
          if (activeFilter === "all") return true;
          if (activeFilter === "resolved") return i.explorer_status === "resolved";
          if (activeFilter === "unresolved") return i.explorer_status === "unresolved";
          if (activeFilter === "suggestion") return i.explorer_status === "suggestion";
          return String(i.severity || "").toLowerCase() === activeFilter;
        });
        if (!filtered.length) {
          issueListContainer.appendChild(createEl("p", "ai-checklist-meta", "No issues match the selected filter."));
          return;
        }
        filtered.forEach(function (issue) {
          var card = createEl("article", "ai-issue-card");
          card.setAttribute("data-severity", issue.severity || "medium");
          var top = createEl("div", "ai-issue-top");
          top.appendChild(createEl("strong", "", issue.title || issue.code || "Issue"));
          top.appendChild(createEl("span", "badge badge-neutral", String(issue.severity || "").toUpperCase() + " · " + String(issue.explorer_status || "").toUpperCase()));
          card.appendChild(top);
          if (issue.explanation) card.appendChild(createEl("p", "", issue.explanation));
          if (issue.recommended_correction) card.appendChild(createEl("p", "ai-issue-fix", "Suggested resolution: " + issue.recommended_correction));
          issueListContainer.appendChild(card);
        });
      }

      [
        ["all", "All"],
        ["critical", "Critical"],
        ["high", "High"],
        ["medium", "Medium"],
        ["low", "Low"],
        ["resolved", "Resolved"],
        ["unresolved", "Unresolved"],
        ["suggestion", "Suggestions"]
      ].forEach(function (pair) {
        var fBtn = createEl("button", "btn btn-outline btn-xs", pair[1]);
        fBtn.type = "button";
        fBtn.addEventListener("click", function () {
          activeFilter = pair[0];
          drawFilteredIssues();
        });
        filterBar.appendChild(fBtn);
      });
      expBox.appendChild(filterBar);
      expBox.appendChild(issueListContainer);
      drawFilteredIssues();
      drPane.appendChild(expBox);

      // 6. Sanitized Agent Execution Logs
      var logs = dr.execution_logs || [];
      if (logs.length) {
        var logBox = createEl("div", "ai-output-box");
        logBox.style.marginTop = "1rem";
        logBox.appendChild(createEl("h4", "", "Sanitized Agent Execution Logs (" + logs.length + ")"));
        var lWrap = createEl("div", "ai-table-wrap");
        var lTable = createEl("table", "ai-table");
        var lHead = document.createElement("thead");
        var lRow = document.createElement("tr");
        ["Seq", "Agent", "Attempt", "Status", "Duration", "Summary"].forEach(function (c) {
          lRow.appendChild(createEl("th", "", c));
        });
        lHead.appendChild(lRow);
        lTable.appendChild(lHead);
        var lBody = document.createElement("tbody");
        logs.forEach(function (l) {
          var tr = document.createElement("tr");
          tr.appendChild(createEl("td", "tabular-nums", "#" + l.execution_sequence));
          tr.appendChild(createEl("td", "", String(l.agent_role || "").replace(/_/g, " ")));
          tr.appendChild(createEl("td", "tabular-nums", String(l.correction_attempt)));
          tr.appendChild(createEl("td", "", l.status));
          tr.appendChild(createEl("td", "tabular-nums", l.latency_ms ? (l.latency_ms / 1000).toFixed(1) + "s" : "—"));
          tr.appendChild(createEl("td", "", l.summary || ""));
          lBody.appendChild(tr);
        });
        lTable.appendChild(lBody);
        lWrap.appendChild(lTable);
        logBox.appendChild(lWrap);
        drPane.appendChild(logBox);
      }

      // 7. Historical Plan Version Comparison (when 2+ versions exist)
      if (versionSelect && versionSelect.options && versionSelect.options.length >= 2 && comparePlansUrl) {
        var verBox = createEl("div", "ai-output-box");
        verBox.style.marginTop = "1rem";
        verBox.appendChild(createEl("h4", "", "Compare Historical Plan Versions (Read-Only)"));
        var cmpRow = createEl("div", "workspace-row-actions");
        var selBase = document.createElement("select");
        selBase.className = "form-select form-select-compact";
        var selTarget = document.createElement("select");
        selTarget.className = "form-select form-select-compact";
        Array.prototype.slice.call(versionSelect.options).forEach(function (opt, i) {
          var o1 = document.createElement("option");
          o1.value = opt.value;
          o1.textContent = opt.textContent;
          if (i === 1) o1.selected = true;
          selBase.appendChild(o1);
          var o2 = document.createElement("option");
          o2.value = opt.value;
          o2.textContent = opt.textContent;
          if (i === 0) o2.selected = true;
          selTarget.appendChild(o2);
        });
        var cmpBtn = createEl("button", "btn btn-secondary btn-xs", "Compare Versions");
        cmpBtn.type = "button";
        var cmpOut = createEl("div", "ai-checklist-meta");
        cmpOut.style.marginTop = "0.5rem";
        cmpBtn.addEventListener("click", function () {
          fetch(comparePlansUrl + "?base=" + encodeURIComponent(selBase.value) + "&target=" + encodeURIComponent(selTarget.value), {
            headers: { "Accept": "application/json" }
          })
            .then(function (r) { return r.json(); })
            .then(function (payload) {
              cmpOut.textContent = "";
              var c = payload && payload.data && payload.data.comparison;
              if (!c) return;
              cmpOut.appendChild(createEl("p", "", "v" + c.base_plan.version_number + " (" + c.base_plan.total_estimated_cost + ") vs v" + c.target_plan.version_number + " (" + c.target_plan.total_estimated_cost + ") · Cost Delta: " + c.cost_delta));
              var d = c.diff || {};
              cmpOut.appendChild(createEl("p", "", "Schedule changes: " + (d.schedule_changes || []).length + " · Budget changes: " + (d.budget_changes || []).length + " · Checklist changes: " + (d.checklist_changes || []).length));
            });
        });
        cmpRow.appendChild(selBase);
        cmpRow.appendChild(selTarget);
        cmpRow.appendChild(cmpBtn);
        verBox.appendChild(cmpRow);
        verBox.appendChild(cmpOut);
        drPane.appendChild(verBox);
      }
    }

    if (decisionRoomUrl) {
      loadDecisionRoom();
    }

    var activePollTimer = null;
    var activePollInFlight = false;
    var cancelRunBtn = document.getElementById("ai-cancel-run-btn");
    var activeRunId = cancelRunBtn ? (cancelRunBtn.getAttribute("data-active-run-id") || "") : "";
    var cancelInFlight = false;

    function syncCancelButton(runId, isActive) {
      if (!cancelRunBtn) return;
      if (runId) activeRunId = runId;
      if (isActive && activeRunId) {
        cancelRunBtn.classList.remove("is-hidden");
        cancelRunBtn.disabled = cancelInFlight;
      } else {
        cancelRunBtn.classList.add("is-hidden");
        cancelRunBtn.disabled = false;
      }
    }

    if (cancelRunBtn) {
      cancelRunBtn.addEventListener("click", function () {
        if (!activeRunId || cancelInFlight) return;
        var tpl = cancelRunBtn.getAttribute("data-cancel-url-template") || "";
        var cancelUrl = tpl.replace("__RUN_ID__", encodeURIComponent(activeRunId));
        if (!cancelUrl) return;
        cancelInFlight = true;
        cancelRunBtn.disabled = true;
        fetch(cancelUrl, {
          method: "POST",
          headers: {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-CSRFToken": getCsrfToken()
          },
          body: JSON.stringify({})
        })
          .then(function (r) { return r.json().then(function (b) { return { ok: r.ok, body: b }; }); })
          .then(function (res) {
            if (res.ok && res.body && res.body.data && res.body.data.run) {
              var cancelledRun = res.body.data.run;
              stopActiveRunPolling();
              if (spinner) spinner.classList.add("is-hidden");
              triggerBtn.disabled = false;
              if (labelEl) labelEl.textContent = "Retry Planning";
              syncCancelButton("", false);
              updateAgentCardsFromRun(cancelledRun, null);
              if (stageSummaryEl) stageSummaryEl.textContent = "AI planning run was cancelled.";
              refreshHistory();
              showFeedback("AI planning run was cancelled.", false);
            } else {
              showFeedback((res.body && res.body.error && res.body.error.message) || "Unable to cancel run.", true);
              syncCancelButton(activeRunId, true);
            }
          })
          .catch(function () {
            showFeedback("Network error while cancelling run.", true);
          })
          .finally(function () {
            cancelInFlight = false;
            if (cancelRunBtn) cancelRunBtn.disabled = false;
          });
      });
    }

    function stopActiveRunPolling() {
      if (activePollTimer) {
        clearInterval(activePollTimer);
        activePollTimer = null;
      }
      activePollInFlight = false;
    }

    function pollActiveRunOnce() {
      if (!runsUrl || activePollInFlight) return;
      activePollInFlight = true;
      fetch(runsUrl, { headers: { "Accept": "application/json" } })
        .then(function (resp) { return resp.ok ? resp.json() : null; })
        .then(function (payload) {
          if (!payload || !payload.data || !Array.isArray(payload.data.runs) || !payload.data.runs.length) {
            return;
          }
          var latestRun = payload.data.runs[0];
          if (latestRun.status === "pending" || latestRun.status === "running") {
            syncCancelButton(latestRun.id, true);
            updateAgentCardsFromRun(latestRun, null);
            return;
          }

          syncCancelButton("", false);
          stopActiveRunPolling();
          if (spinner) spinner.classList.add("is-hidden");
          triggerBtn.disabled = false;

          if (latestRun.status === "completed") {
            if (labelEl) labelEl.textContent = "Refresh Event Plan";
            if (latestPlanUrl) {
              fetch(latestPlanUrl, { headers: { "Accept": "application/json" } })
                .then(function (resp) { return resp.ok ? resp.json() : null; })
                .then(function (planPayload) {
                  var plan = planPayload && planPayload.data && planPayload.data.plan;
                  updateAgentCardsFromRun(latestRun, plan || null);
                  if (plan) {
                    renderPlan(plan);
                    refreshVersionOptions(plan.id);
                    loadDecisionRoom(plan.id);
                    var isNeedsReview = plan.status === "needs_review";
                    var fbMsg = isNeedsReview
                      ? "Agent Trio saved Draft Plan v" + plan.version_number + " as Needs Review. Review remaining findings below."
                      : "Agent Trio completed Draft Plan v" + plan.version_number + " (Draft).";
                    showFeedback(fbMsg, false);
                  }
                  refreshHistory();
                  loadVendors();
                })
                .catch(function () {
                  updateAgentCardsFromRun(latestRun, null);
                  refreshHistory();
                });
            }
          } else if (latestRun.status === "cancelled") {
            if (labelEl) labelEl.textContent = "Retry Planning";
            updateAgentCardsFromRun(latestRun, null);
            if (stageSummaryEl) stageSummaryEl.textContent = "AI planning run was cancelled.";
            refreshHistory();
          } else if (latestRun.status === "failed") {
            if (labelEl) labelEl.textContent = "Retry Planning";
            updateAgentCardsFromRun(latestRun, null);
            refreshHistory();
            showFeedback(
              latestRun.error_message || "We couldn't finish creating your plan right now. Please retry.",
              true
            );
          }
        })
        .catch(function () {})
        .finally(function () {
          activePollInFlight = false;
        });
    }

    function startActiveRunPolling() {
      if (activePollTimer || !runsUrl) return;
      triggerBtn.disabled = true;
      if (spinner) spinner.classList.remove("is-hidden");
      if (labelEl) labelEl.textContent = "Planning in Progress...";
      pollActiveRunOnce();
      activePollTimer = setInterval(pollActiveRunOnce, 2000);
    }

    if (root.getAttribute("data-current-plan-id") && latestPlanUrl) {
      var initialRunsPromise = runsUrl
        ? fetch(runsUrl, { headers: { "Accept": "application/json" } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (rp) {
              if (rp && rp.data && Array.isArray(rp.data.runs) && rp.data.runs.length) {
                latestRunSnapshot = rp.data.runs[0];
              }
            })
            .catch(function () {})
        : Promise.resolve();
      initialRunsPromise.finally(function () {
        fetch(latestPlanUrl, { headers: { "Accept": "application/json" } })
          .then(function (resp) { return resp.ok ? resp.json() : null; })
          .then(function (payload) {
            if (payload && payload.data && payload.data.plan) {
              renderPlan(payload.data.plan);
            }
          })
          .catch(function () {});
      });
    }

    var initialRunStatus = root.getAttribute("data-latest-run-status");
    if (initialRunStatus === "pending" || initialRunStatus === "running") {
      startActiveRunPolling();
    }

    if (versionSelect) {
      versionSelect.addEventListener("change", function () {
        var opt = versionSelect.options[versionSelect.selectedIndex];
        var planUrl = opt && opt.getAttribute("data-plan-url");
        if (!planUrl) return;
        fetch(planUrl, { headers: { "Accept": "application/json" } })
          .then(function (resp) { return resp.json(); })
          .then(function (payload) {
            if (payload && payload.data && payload.data.plan) {
              renderPlan(payload.data.plan);
              loadDecisionRoom(payload.data.plan.id);
            }
          })
          .catch(function () {});
      });
    }
  }

  function initEventPrefill() {
    var panel = document.getElementById("event-prefill-panel");
    var input = document.getElementById("event-prefill-input");
    var btn = document.getElementById("event-prefill-btn");
    var spinner = document.getElementById("event-prefill-spinner");
    var label = document.getElementById("event-prefill-label");
    var statusEl = document.getElementById("event-prefill-status");
    if (!panel || !input || !btn) return;

    var prefillUrl = panel.getAttribute("data-prefill-url");
    var userTz = panel.getAttribute("data-user-timezone") || "UTC";

    function getCsrfToken() {
      var meta = document.querySelector('meta[name="csrf-token"]');
      return meta ? meta.getAttribute("content") : "";
    }

    function setFieldValue(id, value) {
      if (value === null || value === undefined || value === "") return;
      var el = document.getElementById(id);
      if (!el) return;
      el.value = String(value);
    }

    function renderPrefillStatus(prefill, errMessage) {
      if (!statusEl) return;
      statusEl.textContent = "";
      statusEl.classList.remove("is-hidden");
      if (errMessage) {
        var errBox = document.createElement("div");
        errBox.className = "alert alert-error";
        errBox.textContent = errMessage;
        statusEl.appendChild(errBox);
        return;
      }
      var extracted = Array.isArray(prefill.extracted_fields) ? prefill.extracted_fields : [];
      var missing = Array.isArray(prefill.missing_fields) ? prefill.missing_fields : [];
      var notes = Array.isArray(prefill.ambiguity_notes) ? prefill.ambiguity_notes : [];

      var summary = document.createElement("div");
      summary.className = "event-prefill-summary";
      if (extracted.length) {
        var extP = document.createElement("p");
        var extStrong = document.createElement("strong");
        extStrong.textContent = "Extracted: ";
        extP.appendChild(extStrong);
        extP.appendChild(document.createTextNode(extracted.join(", ")));
        summary.appendChild(extP);
      }
      if (missing.length) {
        var missP = document.createElement("p");
        var missStrong = document.createElement("strong");
        missStrong.textContent = "Needs your input: ";
        missP.appendChild(missStrong);
        missP.appendChild(document.createTextNode(missing.join(", ")));
        summary.appendChild(missP);
      }
      if (notes.length) {
        var noteList = document.createElement("ul");
        noteList.className = "event-prefill-notes";
        notes.forEach(function (n) {
          var li = document.createElement("li");
          li.textContent = n;
          noteList.appendChild(li);
        });
        summary.appendChild(noteList);
      }
      statusEl.appendChild(summary);
    }

    btn.addEventListener("click", function () {
      var text = (input.value || "").trim();
      if (text.length < 5) {
        renderPrefillStatus(null, "Please describe your event in at least 5 characters.");
        return;
      }
      btn.disabled = true;
      if (spinner) spinner.classList.remove("is-hidden");
      if (label) label.textContent = "Extracting...";

      fetch(prefillUrl, {
        method: "POST",
        headers: {
          "Accept": "application/json",
          "Content-Type": "application/json",
          "X-CSRFToken": getCsrfToken()
        },
        body: JSON.stringify({ description: text, user_timezone: userTz })
      })
        .then(function (resp) {
          return resp.json().then(function (body) {
            return { ok: resp.ok, body: body };
          });
        })
        .then(function (res) {
          if (res.ok && res.body && res.body.data && res.body.data.prefill) {
            var prefill = res.body.data.prefill;
            var f = prefill.fields || {};
            setFieldValue("title", f.title);
            setFieldValue("event_type", f.event_type);
            var eventTypeInput = document.getElementById("event_type");
            if (eventTypeInput && f.event_type) {
              eventTypeInput.dispatchEvent(new Event("change"));
            }
            setFieldValue("custom_event_type", f.custom_event_type);
            setFieldValue("event_date", f.event_date);
            setFieldValue("end_date", f.end_date);
            setFieldValue("location", f.location);
            setFieldValue("guest_count", f.guest_count);
            setFieldValue("budget_total", f.budget_total);
            setFieldValue("description", f.description);
            setFieldValue("style_vibe", f.style_vibe);

            var hasOptionalPopulated = Boolean(f.custom_event_type || f.style_vibe);
            if (Array.isArray(f.priorities) && f.priorities.length) {
              hasOptionalPopulated = true;
              var checkboxes = Array.prototype.slice.call(
                document.querySelectorAll('#event-intake-form input[name="priorities"], input[form="event-intake-form"][name="priorities"]')
              );
              var presetMap = {};
              checkboxes.forEach(function (cb) {
                presetMap[String(cb.value || "").trim().toLowerCase()] = cb;
              });
              var extraPriorities = [];
              f.priorities.forEach(function (p) {
                var cleaned = String(p || "").trim();
                if (!cleaned) return;
                var match = presetMap[cleaned.toLowerCase()];
                if (match) {
                  match.checked = true;
                } else {
                  extraPriorities.push(cleaned);
                }
              });
              if (extraPriorities.length) {
                setFieldValue("priorities_text", extraPriorities.join(", "));
              }
            }

            if (Array.isArray(f.additional_requirements) && f.additional_requirements.length) {
              hasOptionalPopulated = true;
              setFieldValue("special_requirements", f.additional_requirements.join(", "));
            }

            if (hasOptionalPopulated) {
              var optionalDetails = document.querySelector(".intake-optional-details");
              if (optionalDetails) optionalDetails.open = true;
            }

            var startDateInput = document.getElementById("event_date");
            if (startDateInput) {
              startDateInput.dispatchEvent(new Event("change"));
            }
            renderPrefillStatus(prefill, null);
          } else {
            var msg = (res.body && res.body.error && res.body.error.message) || "Unable to pre-fill right now. You can enter fields manually below.";
            renderPrefillStatus(null, msg);
          }
        })
        .catch(function () {
          renderPrefillStatus(null, "Could not reach the prefill service. Please enter your details manually.");
        })
        .finally(function () {
          btn.disabled = false;
          if (spinner) spinner.classList.add("is-hidden");
          if (label) label.textContent = "Pre-fill Form";
        });
    });
  }

  function initCreateEventValidation() {
    var form = document.querySelector("form[data-simple-event-form]");
    if (!form) return;

    var startDateEl = form.querySelector("#event_date");
    var eventTypeEl = form.querySelector("#event_type");
    var customWrap = document.getElementById("custom-event-type-wrap");
    if (eventTypeEl && customWrap) {
      var syncCustomType = function () {
        if (eventTypeEl.value === "other") {
          customWrap.classList.remove("is-hidden");
        } else {
          customWrap.classList.add("is-hidden");
        }
      };
      eventTypeEl.addEventListener("change", syncCustomType);
      syncCustomType();
    }

    var endDateEl = form.querySelector("#end_date");
    if (startDateEl && endDateEl) {
      var syncEndMin = function () {
        if (startDateEl.value) {
          endDateEl.min = startDateEl.value;
        } else {
          endDateEl.removeAttribute("min");
        }
      };
      startDateEl.addEventListener("change", syncEndMin);
      syncEndMin();
    }

    function setFieldError(fieldId, msg) {
      var input = form.querySelector("#" + fieldId);
      if (!input) return;
      var group = input.closest(".form-group");
      if (!group) return;
      var existing = group.querySelector(".form-error[data-client-error]");
      if (msg) {
        input.classList.add("is-invalid");
        if (!existing) {
          existing = document.createElement("p");
          existing.className = "form-error";
          existing.setAttribute("data-client-error", "true");
          group.appendChild(existing);
        }
        existing.textContent = msg;
      } else {
        input.classList.remove("is-invalid");
        if (existing) existing.remove();
      }
    }

    form.addEventListener("submit", function (e) {
      var hasError = false;
      var requiredChecks = [
        ["title", "Please enter an event name."],
        ["event_type", "Please select an event type."],
        ["event_date", "Please choose a start date."],
        ["location", "Please enter a location."],
        ["guest_count", "Please enter expected guest count."],
        ["budget_total", "Please enter total budget."]
      ];
      requiredChecks.forEach(function (pair) {
        var el = form.querySelector("#" + pair[0]);
        var val = el ? String(el.value || "").trim() : "";
        if (!val) {
          setFieldError(pair[0], pair[1]);
          hasError = true;
        } else {
          setFieldError(pair[0], "");
        }
      });

      if (startDateEl && endDateEl && startDateEl.value && endDateEl.value) {
        if (endDateEl.value < startDateEl.value) {
          setFieldError("end_date", "End date cannot be earlier than start date.");
          hasError = true;
        } else {
          setFieldError("end_date", "");
        }
      } else {
        setFieldError("end_date", "");
      }

      if (hasError) {
        e.preventDefault();
        e.stopImmediatePropagation();
      }
    });
  }

  function initIntelligenceTab() {
    var risksBox = document.getElementById("intel-risks-box");
    var approvalsList = document.getElementById("intel-approvals-list");
    var simBtn = document.getElementById("intel-sim-btn");
    var simOut = document.getElementById("intel-sim-output");
    var shareBtn = document.getElementById("intel-share-btn");
    var revokeBtn = document.getElementById("intel-revoke-share-btn");
    var shareOut = document.getElementById("intel-share-output");
    var approveBtn = document.getElementById("intel-approve-btn");
    var approveInput = document.getElementById("intel-approval-summary");
    if (!risksBox && !simBtn) return;

    function getCsrf() {
      var m = document.querySelector('meta[name="csrf-token"]');
      return m ? m.getAttribute("content") : "";
    }

    function loadIntel() {
      var intelUrl = risksBox && risksBox.getAttribute("data-intel-url");
      if (!intelUrl) return;
      fetch(intelUrl, { headers: { Accept: "application/json" } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (payload) {
          if (!payload || !payload.data) return;
          var d = payload.data;
          risksBox.textContent = "";
          var h = document.createElement("h4");
          h.textContent = "Event Risk Intelligence & Cost Forecast";
          risksBox.appendChild(h);

          var f = d.forecast || {};
          var fp = document.createElement("p");
          fp.textContent = "Projected Final Total: " + (f.currency || "") + " " + (f.projected_final_total || "0.00") + " (" + (f.label || "Estimate") + ")";
          risksBox.appendChild(fp);

          var risks = d.risks || [];
          if (!risks.length) {
            var okP = document.createElement("p");
            okP.className = "ai-checklist-meta";
            okP.textContent = "No active risks detected.";
            risksBox.appendChild(okP);
          } else {
            var ul = document.createElement("ul");
            risks.forEach(function (rk) {
              var li = document.createElement("li");
              li.textContent = "[" + String(rk.severity || "").toUpperCase() + "] " + rk.title + " — " + rk.detail;
              ul.appendChild(li);
            });
            risksBox.appendChild(ul);
          }

          if (approvalsList) {
            var apps = d.approvals || [];
            approvalsList.textContent = "";
            if (!apps.length) {
              approvalsList.textContent = "No approvals recorded yet.";
            } else {
              var aul = document.createElement("ul");
              apps.forEach(function (ap) {
                var ali = document.createElement("li");
                ali.textContent = ap.approved_by_name + ": " + ap.summary + " (" + String(ap.approved_at || "").slice(0, 10) + ")";
                aul.appendChild(ali);
              });
              approvalsList.appendChild(aul);
            }
          }
        })
        .catch(function () {});
    }

    loadIntel();

    if (simBtn && simOut) {
      simBtn.addEventListener("click", function () {
        var url = simBtn.getAttribute("data-sim-url");
        if (!url) return;
        fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrf() },
          body: JSON.stringify({
            guest_count_delta: Number(document.getElementById("sim-guest-delta").value || 0),
            budget_delta: String(document.getElementById("sim-budget-delta").value || "0"),
            duration_days_delta: Number(document.getElementById("sim-days-delta").value || 0),
          }),
        })
          .then(function (r) { return r.json(); })
          .then(function (payload) {
            var s = payload && payload.data && payload.data.simulation && payload.data.simulation.simulated;
            if (!s) return;
            simOut.textContent = "Simulated: " + s.guest_count + " guests · Cap " + payload.data.simulation.currency + " " + s.budget_total + " · Est. w/ Contingency " + s.projected_total_with_contingency + " · Remaining " + s.projected_remaining + " (" + s.cost_per_guest + "/guest)";
          })
          .catch(function () {});
      });
    }

    if (shareBtn && shareOut) {
      shareBtn.addEventListener("click", function () {
        fetch(shareBtn.getAttribute("data-share-url"), {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrf() },
          body: JSON.stringify({ expires_days: 7 }),
        })
          .then(function (r) { return r.json(); })
          .then(function (payload) {
            var sh = payload && payload.data && payload.data.share;
            if (sh && sh.share_url) {
              shareOut.textContent = "Read-only share URL: " + window.location.origin + sh.share_url;
            }
          })
          .catch(function () {});
      });
    }

    if (revokeBtn && shareOut) {
      revokeBtn.addEventListener("click", function () {
        fetch(revokeBtn.getAttribute("data-share-url"), {
          method: "DELETE",
          headers: { "X-CSRFToken": getCsrf() },
        })
          .then(function (r) { return r.json(); })
          .then(function (payload) {
            var cnt = payload && payload.data ? payload.data.revoked_count : 0;
            shareOut.textContent = "Revoked " + cnt + " active share link(s).";
          })
          .catch(function () {});
      });
    }

    if (approveBtn && approveInput) {
      approveBtn.addEventListener("click", function () {
        var summary = (approveInput.value || "").trim();
        if (summary.length < 4) return;
        fetch(approveBtn.getAttribute("data-approve-url"), {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrf() },
          body: JSON.stringify({ action_type: "plan_decision", summary: summary }),
        })
          .then(function (r) { return r.ok ? r.json() : null; })
          .then(function (payload) {
            if (payload && payload.data && payload.data.approval) {
              approveInput.value = "";
              loadIntel();
            }
          })
          .catch(function () {});
      });
    }
  }

  function initPdfReportDownload() {
    var btn = document.getElementById("download-complete-pdf-btn");
    if (!btn) return;
    var spinner = document.getElementById("download-pdf-spinner");
    var label = document.getElementById("download-pdf-label");
    var feedbackEl = document.getElementById("ai-studio-feedback");
    var downloading = false;

    btn.addEventListener("click", function () {
      var pdfUrl = btn.getAttribute("data-pdf-url");
      if (!pdfUrl || downloading) return;
      downloading = true;
      btn.disabled = true;
      if (spinner) spinner.classList.remove("is-hidden");
      if (label) label.textContent = "Generating PDF...";

      fetch(pdfUrl, { headers: { "Accept": "application/pdf" } })
        .then(function (resp) {
          if (!resp.ok) {
            throw new Error("Could not generate the complete PDF report.");
          }
          var cd = resp.headers.get("Content-Disposition") || "";
          var match = cd.match(/filename="([^"]+)"/i);
          var filename = match ? match[1] : "Agent-Trio-Complete-Event-Report.pdf";
          return resp.blob().then(function (blob) {
            return { blob: blob, filename: filename };
          });
        })
        .then(function (result) {
          var url = window.URL.createObjectURL(result.blob);
          var a = document.createElement("a");
          a.href = url;
          a.download = result.filename;
          document.body.appendChild(a);
          a.click();
          a.remove();
          window.URL.revokeObjectURL(url);
        })
        .catch(function (err) {
          if (feedbackEl) {
            feedbackEl.className = "alert alert-error";
            feedbackEl.textContent = (err && err.message) || "Failed to download PDF report.";
            feedbackEl.classList.remove("is-hidden");
          }
        })
        .finally(function () {
          downloading = false;
          btn.disabled = false;
          if (spinner) spinner.classList.add("is-hidden");
          if (label) label.textContent = "Download Complete Event Report (PDF)";
        });
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    initPasswordToggles();
    initMobileNav();
    initAlertDismiss();
    initCreateEventValidation();
    initLoadingForms();
    initConfirmModal();
    initScrollReveal();
    initMacosDock();
    initStudioTabs();
    initAiStudio();
    initEventPrefill();
    initIntelligenceTab();
    initPdfReportDownload();
  });
})();
