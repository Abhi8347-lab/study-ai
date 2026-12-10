(function () {
  function getCsrfToken() {
    const csrfMeta = document.querySelector('meta[name="csrf-token"]');
    return csrfMeta ? (csrfMeta.getAttribute('content') || '') : '';
  }

  function setCsrfToken(token) {
    if (!token) return;
    const csrfMeta = document.querySelector('meta[name="csrf-token"]');
    if (csrfMeta) {
      csrfMeta.setAttribute('content', token);
    }
    document.querySelectorAll('input[name="csrf_token"]').forEach((input) => {
      input.value = token;
    });
  }

  let refreshInFlight = null;
  async function refreshCsrfToken() {
    if (refreshInFlight) return refreshInFlight;
    refreshInFlight = fetch('/api/csrf-token', {
      method: 'GET',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { Accept: 'application/json' }
    })
      .then((resp) => (resp.ok ? resp.json() : null))
      .then((data) => {
        if (data && data.csrf_token) {
          setCsrfToken(data.csrf_token);
          return data.csrf_token;
        }
        return getCsrfToken();
      })
      .catch(() => getCsrfToken())
      .finally(() => {
        refreshInFlight = null;
      });
    return refreshInFlight;
  }

  async function csrfFetch(url, options = {}) {
    const buildInit = () => {
      const headers = new Headers(options.headers || {});
      const token = getCsrfToken();
      if (token) {
        headers.set('X-CSRFToken', token);
      }
      if (!headers.has('Accept')) {
        headers.set('Accept', 'application/json');
      }
      return {
        ...options,
        credentials: 'same-origin',
        headers
      };
    };

    let resp = await fetch(url, buildInit());
    if (resp.status === 400) {
      let freshToken = '';
      try {
        const cloned = resp.clone();
        const errData = await cloned.json();
        if (errData && errData.csrf_token) {
          freshToken = errData.csrf_token;
          setCsrfToken(freshToken);
        }
      } catch (_e) {
        // Non-JSON 400 fallback
      }
      if (!freshToken) {
        freshToken = await refreshCsrfToken();
      }
      if (freshToken) {
        resp = await fetch(url, buildInit());
      }
    }
    return resp;
  }

  window.StudyFlowCSRF = {
    getToken: getCsrfToken,
    refresh: refreshCsrfToken,
    fetch: csrfFetch
  };

  // Keep form & AJAX CSRF tokens fresh when returning to an idle tab or every 30 mins
  let lastRefreshAt = Date.now();
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && Date.now() - lastRefreshAt > 5 * 60 * 1000) {
      lastRefreshAt = Date.now();
      refreshCsrfToken();
    }
  });
  setInterval(() => {
    lastRefreshAt = Date.now();
    refreshCsrfToken();
  }, 30 * 60 * 1000);

  // Theme management
  const root = document.documentElement;
  const savedTheme = localStorage.getItem('studyflow_theme');
  if (savedTheme === 'dark' || savedTheme === 'light') {
    root.setAttribute('data-theme', savedTheme);
  }

  window.toggleTheme = function () {
    const current = root.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
    const next = current === 'dark' ? 'light' : 'dark';
    root.setAttribute('data-theme', next);
    localStorage.setItem('studyflow_theme', next);
    if (document.body.dataset.hasStudent === 'true') {
      csrfFetch('/api/student/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ theme: next })
      }).catch(() => {});
    }
  };

  // Mobile sidebar drawer
  window.toggleSidebar = function () {
    const sb = document.getElementById('app-sidebar');
    const ov = document.getElementById('sidebar-overlay');
    if (sb) sb.classList.toggle('open');
    if (ov) ov.classList.toggle('open');
  };

  // Student activity heartbeat every 45s
  if (document.body.dataset.hasStudent === 'true') {
    const sendHeartbeat = () => {
      csrfFetch('/api/student/heartbeat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ page: window.location.pathname })
      }).catch(() => {});
    };
    setInterval(sendHeartbeat, 45000);
  }

  // Unit completion toggle
  document.addEventListener('change', async function (e) {
    const target = e.target;
    if (target.classList.contains('js-unit-toggle')) {
      const unitId = target.dataset.unitId;
      try {
        const resp = await csrfFetch(`/api/progress/unit/${unitId}/toggle`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' }
        });
        const data = await resp.json();
        if (data.ok) {
          const badge = document.getElementById(`unit-badge-${unitId}`);
          if (badge) {
            badge.textContent = data.is_completed ? 'Completed' : 'Pending';
            badge.className = data.is_completed ? 'badge badge-success' : 'badge badge-neutral';
          }
          const subjPctEl = document.getElementById('subject-completion-pct');
          const subjBarEl = document.getElementById('subject-completion-bar');
          const subjCountEl = document.getElementById('subject-completion-count');
          if (subjPctEl) subjPctEl.textContent = `${data.subject_pct}%`;
          if (subjBarEl) subjBarEl.style.width = `${data.subject_pct}%`;
          if (subjCountEl) subjCountEl.textContent = `${data.subject_done} / ${data.subject_total} units completed`;
        }
      } catch (err) {
        console.error(err);
      }
    }

    if (target.classList.contains('js-task-toggle')) {
      const taskId = target.dataset.taskId;
      const row = target.closest('.list-row');
      try {
        const resp = await csrfFetch(`/api/tasks/${taskId}/toggle`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' }
        });
        const data = await resp.json();
        if (data.ok && row) {
          row.classList.toggle('completed', data.is_completed);
        }
      } catch (err) {
        console.error(err);
      }
    }

    if (target.classList.contains('js-practical-toggle')) {
      const subjectId = target.dataset.subjectId;
      const recordEl = document.getElementById(`prac-record-${subjectId}`);
      const obsEl = document.getElementById(`prac-obs-${subjectId}`);
      try {
        const resp = await csrfFetch(`/api/progress/practical/${subjectId}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            record_ready: recordEl ? recordEl.checked : false,
            observation_ready: obsEl ? obsEl.checked : false
          })
        });
        const data = await resp.json();
        const statusEl = document.getElementById(`prac-status-${subjectId}`);
        if (data.ok && statusEl) {
          statusEl.textContent = data.status;
          statusEl.className = 'badge ' + (data.status === 'Ready' ? 'badge-success' : data.status === 'In Progress' ? 'badge-warning' : 'badge-neutral');
        }
      } catch (err) {
        console.error(err);
      }
    }
  });

  // ChatGPT Prompt Modal & Redirect
  window.openChatGPTFlow = async function (resourceId, mode) {
    try {
      const resp = await fetch(`/api/resources/${resourceId}/chatgpt/${mode}`, {
        credentials: 'same-origin'
      });
      const data = await resp.json();
      if (data.error) {
        alert(data.error);
        return;
      }

      const modal = document.getElementById('chatgpt-modal');
      if (modal) {
        document.getElementById('chatgpt-modal-title').textContent =
          mode === 'summary' ? 'Generate Summary in ChatGPT' : 'Create Revision Material in ChatGPT';
        document.getElementById('chatgpt-modal-meta').textContent =
          `${data.subject_name} · ${data.unit_name} · ${data.resource_title}`;
        document.getElementById('chatgpt-prompt-textarea').value = data.prompt;
        document.getElementById('chatgpt-limitation-text').textContent = data.limitation_notice;
        document.getElementById('chatgpt-open-link').href = data.chatgpt_url;
        document.getElementById('chatgpt-download-link').href = `/resources/${resourceId}/download`;
        modal.classList.add('open');
      } else {
        window.open(data.chatgpt_url, '_blank', 'noopener,noreferrer');
      }
    } catch (err) {
      console.error(err);
      alert('Unable to prepare ChatGPT prompt.');
    }
  };

  window.closeChatGPTModal = function () {
    const modal = document.getElementById('chatgpt-modal');
    if (modal) modal.classList.remove('open');
  };

  window.copyChatGPTPrompt = function () {
    const ta = document.getElementById('chatgpt-prompt-textarea');
    if (!ta) return;
    navigator.clipboard.writeText(ta.value).then(() => {
      const btn = document.getElementById('chatgpt-copy-btn');
      if (btn) {
        const orig = btn.textContent;
        btn.textContent = 'Copied to Clipboard';
        setTimeout(() => { btn.textContent = orig; }, 2000);
      }
    });
  };
})();
