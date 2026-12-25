(function () {
  // Theme
  const root = document.documentElement;
  const saved = localStorage.getItem("studyflow_theme");
  if (saved === "dark" || saved === "light") root.setAttribute("data-theme", saved);

  function setTheme(next) {
    root.setAttribute("data-theme", next);
    localStorage.setItem("studyflow_theme", next);
  }

  const themeToggle = document.getElementById("themeToggle");
  if (themeToggle) {
    themeToggle.addEventListener("click", function () {
      const current = root.getAttribute("data-theme") === "dark" ? "dark" : "light";
      setTheme(current === "dark" ? "light" : "dark");
    });
  }

  // Mobile sidebar
  window.toggleSidebar = function () {
    const sb = document.getElementById("app-sidebar");
    const ov = document.getElementById("sidebarOverlay");
    if (sb) sb.classList.toggle("open");
    if (ov) ov.classList.toggle("open");
  };

  // Clickable rows
  document.querySelectorAll(".clickable-row[data-href]").forEach(function (row) {
    row.addEventListener("click", function (e) {
      if (e.target.closest("a, button, input, label")) return;
      const href = row.getAttribute("data-href");
      if (href) window.location.href = href;
    });
  });

  function setText(id, value) { const el = document.getElementById(id); if (el) el.textContent = value; }
  function setWidth(id, value) { const el = document.getElementById(id); if (el) el.style.width = value + "%"; }

  async function postJSON(url) {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Accept": "application/json" },
      body: JSON.stringify({})
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || "Request failed");
    return data;
  }

  function applySubjectProgress(data) {
    if (!data || !data.subject_progress) return;
    setText("subjectPercent", data.subject_progress.percent);
    setWidth("subjectBar", data.subject_progress.percent);
    setText("subjectCount", data.subject_progress.completed);
    if (data.overall) {
      setText("overallPercent", data.overall.percent);
      setWidth("overallBar", data.overall.percent);
      setText("overallCount", data.overall.completed);
    }
  }

  // Unit toggles (subject page)
  document.addEventListener("change", async function (e) {
    const t = e.target;

    if (t.classList && t.classList.contains("js-unit-toggle")) {
      const unitId = t.dataset.unitId;
      const row = document.getElementById("unit-card-" + unitId);
      const label = document.getElementById("unit-badge-" + unitId);
      try {
        const data = await postJSON("/api/progress/unit/" + unitId);
        if (row) row.classList.toggle("completed", !!data.completed);
        if (label) label.textContent = data.completed ? "Completed" : "Mark complete";
        // sync checkbox state with server truth
        t.checked = !!data.completed;
        applySubjectProgress(data);
      } catch (err) {
        console.error(err);
        t.checked = !t.checked; // revert
      }
    }

    if (t.classList && t.classList.contains("js-exp-toggle")) {
      const expId = t.dataset.expId;
      const row = document.getElementById("exp-row-" + expId);
      try {
        const data = await postJSON("/api/progress/experiment/" + expId);
        if (row) row.classList.toggle("completed", !!data.completed);
        t.checked = !!data.completed;
        applySubjectProgress(data);
      } catch (err) {
        console.error(err);
        t.checked = !t.checked;
      }
    }
  });

  // Admin: File picker buttons, upload validation & status feedback
  function formatBytes(bytes) {
    if (!bytes && bytes !== 0) return "";
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / (1024 * 1024)).toFixed(2) + " MB";
  }

  function setUploadStatus(form, msg, isError) {
    const el = form.querySelector(".js-upload-status");
    if (!el) return;
    el.textContent = msg || "";
    el.classList.toggle("is-error", !!isError);
    el.classList.toggle("is-ok", !isError && !!msg);
  }

  function validateSelectedFile(form, input) {
    if (!input || !input.files || input.files.length === 0) {
      return { ok: false, empty: true, message: "Please select a file first." };
    }
    const file = input.files[0];
    const allowedRaw = (form.dataset.allowed || "").split(",").filter(Boolean);
    const maxMb = parseFloat(form.dataset.maxMb || "16");
    const ext = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
    if (allowedRaw.length && !allowedRaw.includes(ext)) {
      return {
        ok: false,
        empty: false,
        message: "Unsupported file format (." + (ext || "unknown") + ")."
      };
    }
    if (file.size === 0) {
      return { ok: false, empty: false, message: "Selected file is empty." };
    }
    if (file.size > maxMb * 1024 * 1024) {
      return {
        ok: false,
        empty: false,
        message: "File exceeds maximum upload size (" + maxMb + " MB)."
      };
    }
    return { ok: true, empty: false, message: "Ready: " + file.name + " (" + formatBytes(file.size) + ")" };
  }

  document.querySelectorAll(".js-pick-file").forEach(function (btn) {
    btn.addEventListener("click", function () {
      const targetId = btn.getAttribute("data-target");
      const input = targetId ? document.getElementById(targetId) : null;
      if (input) input.click();
    });
  });

  document.querySelectorAll(".js-upload-input").forEach(function (input) {
    input.addEventListener("change", function () {
      const form = input.closest(".js-upload-form");
      if (!form) return;
      if (!input.files || input.files.length === 0) {
        setUploadStatus(form, "", false);
        return;
      }
      const res = validateSelectedFile(form, input);
      setUploadStatus(form, res.message, !res.ok);
    });
  });

  document.querySelectorAll(".js-upload-form").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      const input = form.querySelector(".js-upload-input");
      const res = validateSelectedFile(form, input);
      if (!res.ok) {
        e.preventDefault();
        setUploadStatus(form, res.message, true);
        if (res.empty && input) {
          input.click();
        }
        return;
      }
      const submitBtn = form.querySelector('button[type="submit"]');
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.dataset.origText = submitBtn.textContent;
        submitBtn.textContent = "Uploading...";
      }
      setUploadStatus(form, "Uploading file...", false);
    });
  });

  // Admin: Subject deletion confirmation modal
  const deleteModal = document.getElementById("deleteConfirmModal");
  const deleteModalMsg = document.getElementById("deleteModalMessage");
  const deleteModalCancel = document.getElementById("deleteModalCancel");
  const deleteModalConfirm = document.getElementById("deleteModalConfirm");
  let pendingDeleteForm = null;

  function closeDeleteModal() {
    if (!deleteModal) return;
    deleteModal.hidden = true;
    deleteModal.setAttribute("aria-hidden", "true");
    pendingDeleteForm = null;
    if (deleteModalConfirm) {
      deleteModalConfirm.disabled = false;
      deleteModalConfirm.textContent = "Delete Subject";
    }
  }

  if (deleteModal) {
    document.querySelectorAll(".js-delete-subject-form").forEach(function (form) {
      form.addEventListener("submit", function (e) {
        if (form.dataset.confirmed === "1") return;
        e.preventDefault();
        pendingDeleteForm = form;
        const code = form.dataset.subjectCode || "this subject";
        const name = form.dataset.subjectName || "";
        if (deleteModalMsg) {
          deleteModalMsg.textContent =
            "Delete " + code + (name ? " (" + name + ")" : "") +
            " and all its units, experiments, resources, and student progress? This cannot be undone.";
        }
        deleteModal.hidden = false;
        deleteModal.setAttribute("aria-hidden", "false");
        if (deleteModalCancel) deleteModalCancel.focus();
      });
    });

    if (deleteModalCancel) {
      deleteModalCancel.addEventListener("click", closeDeleteModal);
    }
    if (deleteModalConfirm) {
      deleteModalConfirm.addEventListener("click", function () {
        if (!pendingDeleteForm) return;
        deleteModalConfirm.disabled = true;
        deleteModalConfirm.textContent = "Deleting...";
        pendingDeleteForm.dataset.confirmed = "1";
        pendingDeleteForm.submit();
      });
    }
    deleteModal.addEventListener("click", function (e) {
      if (e.target === deleteModal) closeDeleteModal();
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !deleteModal.hidden) closeDeleteModal();
    });
  }
})();
