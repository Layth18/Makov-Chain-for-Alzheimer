function renderMatrix(container, data, cssClass, hue) {
  let html = `<table class="matrix ${cssClass}"><thead><tr><th></th>`;
  data.states.forEach((s) => (html += `<th>${s}</th>`));
  html += '</tr></thead><tbody>';

  data.rows.forEach((row, rowIdx) => {
    html += `<tr><th>${row.state}</th>`;
    row.values.forEach((v, colIdx) => {
      const intensity = Math.min(1, v / 100);
      const lightness = 94 - intensity * 52;
      const saturation = 42 + intensity * 26;
      const bg = `hsl(${hue}, ${saturation}%, ${lightness}%)`;
      const textColor = lightness < 58 ? '#FFFFFF' : 'var(--ink)';
      const label = `${v.toFixed(2)}%`;
      const delay = (rowIdx * row.values.length + colIdx) * 0.035;
      html += `<td style="background:${bg}; color:${textColor}; animation-delay:${delay}s">${label}</td>`;
    });
    html += '</tr>';
  });
  html += '</tbody></table>';
  container.innerHTML = html;
}

function renderSingleStateForecast(container, data, selectedState) {
  const targetRow = data.rows.find((r) => r.state === selectedState);
  if (!targetRow) {
    container.innerHTML =
      '<p class="error-msg">State not found in prediction output.</p>';
    return;
  }

  const maxVal = Math.max(...targetRow.values);

  let html = `
    <div class="single-state-card">
      <div class="single-state-header">
        <span class="state-badge">${selectedState}</span>
        <span>Transition Probabilities over ${data.delta_months || 'N/A'} Months</span>
      </div>
      <div class="bars-container">
  `;

  data.states.forEach((targetState, i) => {
    const val = targetRow.values[i];
    const isHighest = val === maxVal;
    const barWidth = Math.max(val, 2);

    html += `
      <div class="bar-row ${isHighest ? 'dominant' : ''}">
        <div class="bar-info">
          <span class="target-label">${selectedState} &rarr; ${targetState}</span>
          <span class="bar-value">${val.toFixed(2)}%</span>
        </div>
        <div class="bar-track">
          <div class="bar-fill" style="width: ${barWidth}%;"></div>
        </div>
      </div>
    `;
  });

  html += `</div></div>`;
  container.innerHTML = html;
}

async function loadBaseline(months = 12) {
  const wrap = document.getElementById('baseline-wrap');
  try {
    const res = await fetch(`/api/baseline-matrix?months=${encodeURIComponent(months)}`);
    const data = await res.json();
    if (!res.ok) {
      showError(wrap, data.error);
      return;
    }
    renderMatrix(wrap, data, 'baseline-table', 262);
    document.getElementById('baseline-horizon').textContent = `horizon: ${data.delta_months} months`;
  } catch (err) {
    showError(wrap, 'Could not reach the server. Check that the Flask app is running.');
  }
}

function showError(container, message) {
  const p = document.createElement('p');
  p.className = 'error-msg';
  p.textContent = message;  // textContent: never interpret server text as HTML
  container.replaceChildren(p);
}

const FORM_FIELDS = [
  'delta_months', 'model', 'current_state', 'age', 'female', 'education',
  'apoe4', 'mmse', 'cdrsb', 'faq', 'hippocampus_z',
];

function initForecastForm() {
  document
    .getElementById('forecast-form')
    .addEventListener('submit', async (e) => {
      e.preventDefault();

      const form = e.target;
      const payload = {};
      FORM_FIELDS.forEach((name) => (payload[name] = form.elements[name].value));
      const wrap = document.getElementById('forecast-wrap');

      wrap.innerHTML = '<p class="loading">Generating forecast&hellip;</p>';

      try {
        const res = await fetch('/api/forecast', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });

        const data = await res.json();
        if (!res.ok) {
          showError(wrap, data.error);
          return;
        }

        if (data.selected_state && data.selected_state !== 'ALL') {
          renderSingleStateForecast(wrap, data, data.selected_state);
        } else {
          renderMatrix(wrap, data, 'forecast-table', 278);
        }

        const note = document.createElement('p');
        note.className = 'matrix-note';
        const modelName = data.model === 'ctmc' ? 'Markov CTMC' : 'logistic regression';
        note.textContent = `${modelName}, ${data.delta_months}-month horizon, model ${data.model_version.slice(0, 12)}.`;
        wrap.appendChild(note);
        loadBaseline(data.delta_months);
      } catch (err) {
        showError(wrap, 'Could not reach the server. Check that the Flask app is running.');
      }
    });
}

document.addEventListener('DOMContentLoaded', () => {
  loadBaseline();
  initForecastForm();
});