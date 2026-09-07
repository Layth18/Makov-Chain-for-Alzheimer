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

async function loadBaseline() {
  const wrap = document.getElementById('baseline-wrap');
  try {
    const res = await fetch('/api/baseline-matrix');
    const data = await res.json();
    renderMatrix(wrap, data, 'baseline-table', 262);
  } catch (err) {
    wrap.innerHTML =
      '<p class="error-msg">Could not reach the server. Check that the Flask app is running.</p>';
  }
}

function initForecastForm() {
  document
    .getElementById('forecast-form')
    .addEventListener('submit', async (e) => {
      e.preventDefault();

      const delta_months = document.getElementById('delta-months').value;
      const hippocampus_z = document.getElementById('hippo-z').value;
      const mmse = document.getElementById('mmse-raw').value;
      const current_state = document.getElementById('current-state').value;
      const wrap = document.getElementById('forecast-wrap');

      wrap.innerHTML = '<p class="loading">Generating forecast&hellip;</p>';

      try {
        const res = await fetch('/api/forecast', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            delta_months,
            hippocampus_z,
            mmse,
            current_state,
          }),
        });

        const data = await res.json();
        if (!res.ok) {
          wrap.innerHTML = `<p class="error-msg">${data.error}</p>`;
          return;
        }

        if (data.selected_state && data.selected_state !== 'ALL') {
          renderSingleStateForecast(wrap, data, data.selected_state);
        } else {
          renderMatrix(wrap, data, 'forecast-table', 278);
        }

        const note = document.createElement('p');
        note.className = 'matrix-note';
        note.textContent = `MMSE ${data.mmse_raw} normalized to a z-score of ${data.mmse_z} for the model.`;
        wrap.appendChild(note);
      } catch (err) {
        wrap.innerHTML =
          '<p class="error-msg">Could not reach the server. Check that the Flask app is running.</p>';
      }
    });
}

document.addEventListener('DOMContentLoaded', () => {
  loadBaseline();
  initForecastForm();
});