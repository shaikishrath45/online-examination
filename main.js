document.addEventListener('DOMContentLoaded', function () {
  const timerEl = document.getElementById('timer');
  if (timerEl) {
    let remaining = parseInt(timerEl.dataset.duration || '0', 10);
    const form = document.getElementById('exam-form');
    const updateDisplay = () => {
      const minutes = Math.floor(remaining / 60);
      const seconds = remaining % 60;
      timerEl.textContent = ` • Time left: ${minutes}m ${seconds}s`;
    };
    updateDisplay();
    const interval = setInterval(() => {
      remaining -= 1;
      if (remaining <= 0) {
        clearInterval(interval);
        timerEl.textContent = ' • Time up. Submitting...';
        if (form) form.submit();
      } else {
        updateDisplay();
      }
    }, 1000);
  }
});
