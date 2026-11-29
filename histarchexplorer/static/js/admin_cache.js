// Live progress and job actions for the cache dashboard.
(() => {
  const dashboard = document.getElementById('cacheDashboard');
  if (!dashboard) return;

  const POLL_MS = 4000;
  const MAX_POLL_FAILURES = 3;
  const cards = dashboard.querySelectorAll('[data-cache-job]');
  let consecutiveFailures = 0;

  const postAction = (url) => {
    if (typeof submitPostAction === 'function') {
      submitPostAction(url);
      return;
    }
    const form = document.createElement('form');
    form.method = 'POST';
    form.action = url;
    const token = document.querySelector('meta[name="csrf-token"]');
    if (token) {
      const input = document.createElement('input');
      input.type = 'hidden';
      input.name = 'csrf_token';
      input.value = token.getAttribute('content') || '';
      form.appendChild(input);
    }
    document.body.appendChild(form);
    form.submit();
  };

  dashboard.querySelectorAll('[data-cancel-job]').forEach((button) => {
    button.addEventListener('click', () => {
      const url = button.dataset.cancelUrl;
      if (url && confirm(button.dataset.confirmLabel || 'Cancel this job?')) {
        postAction(url);
      }
    });
  });

  const doneCount = (key, job) => (
    key === 'vocabulary'
      ? (job.successful || 0) + (job.failed || 0)
      : (job.processed || 0));

  const updateErrors = (card, errors) => {
    const wrapper = card.querySelector('[data-job-errors]');
    const list = card.querySelector('[data-job-errors-list]');
    if (!wrapper || !list) return;
    if (!Array.isArray(errors) || errors.length === 0) {
      wrapper.classList.add('d-none');
      list.replaceChildren();
      return;
    }
    const items = errors.map((entry) => {
      const li = document.createElement('li');
      li.textContent = `#${entry.id}: ${entry.error}`;
      return li;
    });
    list.replaceChildren(...items);
    wrapper.classList.remove('d-none');
  };

  const updateCard = (card, job) => {
    const key = card.dataset.cacheJob;
    const done = doneCount(key, job);
    const active = ['queued', 'running'].includes(job.state);
    const values = {
      ...job,
      done,
      state: card.dataset.stateLabels
        ? JSON.parse(card.dataset.stateLabels)[job.state]
        : job.state};
    card.querySelectorAll('[data-job-field]').forEach((element) => {
      const value = values[element.dataset.jobField];
      element.textContent = value === '' || value === undefined ? '—' : value;
    });
    const modeBadge = card.querySelector('[data-job-mode]');
    if (modeBadge) {
      modeBadge.textContent = job.mode || '';
      modeBadge.classList.toggle('d-none', !job.mode);
    }
    const cancelBtn = card.querySelector('[data-cancel-job]');
    if (cancelBtn) {
      cancelBtn.classList.toggle('d-none', !active);
    }
    updateErrors(card, job.errors);
    const progress = card.querySelector('[data-job-progress]');
    progress.max = job.total || 1;
    progress.value = done;
    card.dataset.jobActive = active;
  };

  const poll = async () => {
    try {
      const response = await fetch(dashboard.dataset.statusUrl);
      if (response.status === 401 || response.status === 403) {
        console.warn('Cache status polling stopped:', response.status);
        return;
      }
      if (!response.ok) throw new Error(response.status);
      const status = await response.json();
      consecutiveFailures = 0;
      cards.forEach((card) => updateCard(card, status[card.dataset.cacheJob]));
    } catch (error) {
      consecutiveFailures += 1;
      console.warn('Cache status unavailable', error);
      if (consecutiveFailures >= MAX_POLL_FAILURES) return;
    }
    schedule(consecutiveFailures);
  };

  const schedule = (failures = 0) => {
    const active = [...cards].some((card) => card.dataset.jobActive === 'true');
    if (active) {
      const delay = POLL_MS * (2 ** failures);
      setTimeout(poll, delay);
    }
  };

  schedule();
})();
