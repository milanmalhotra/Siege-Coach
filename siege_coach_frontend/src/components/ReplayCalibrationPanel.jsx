function numberField(label, value, onChange, step) {
  return (
    <label className="replay-calibration-field">
      {label}
      <input
        type="number"
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
      />
    </label>
  )
}

function formatValues(calibration) {
  return [
    `rotationDeg: ${calibration.rotationDeg},`,
    `scale: ${calibration.scale},`,
    `offsetX: ${calibration.offsetX},`,
    `offsetY: ${calibration.offsetY},`,
    `mirror: ${calibration.mirror ?? false},`,
  ].join('\n')
}

export default function ReplayCalibrationPanel({ calibration, onChange, onReset }) {
  function set(key) {
    return (value) => onChange({ ...calibration, [key]: value })
  }

  function copyValues() {
    navigator.clipboard?.writeText(formatValues(calibration)).catch(() => {})
  }

  return (
    <div className="replay-calibration-panel">
      <p className="rajdhani replay-calibration-title">Calibration (dev only)</p>
      <div className="replay-calibration-fields">
        {numberField('Rotation (deg)', calibration.rotationDeg, set('rotationDeg'), 0.5)}
        {numberField('Scale (px/m)', calibration.scale, set('scale'), 0.1)}
        {numberField('Offset X', calibration.offsetX, set('offsetX'), 0.5)}
        {numberField('Offset Y', calibration.offsetY, set('offsetY'), 0.5)}
        <label className="replay-calibration-field replay-calibration-checkbox">
          Mirror
          <input
            type="checkbox"
            checked={!!calibration.mirror}
            onChange={(e) => set('mirror')(e.target.checked)}
          />
        </label>
      </div>
      <div className="replay-calibration-actions">
        <button type="button" className="replay-calibration-button" onClick={copyValues}>
          Copy values
        </button>
        <button type="button" className="replay-calibration-button" onClick={onReset}>
          Reset to default
        </button>
      </div>
      <textarea
        className="replay-calibration-output mono"
        readOnly
        rows={5}
        value={formatValues(calibration)}
      />
    </div>
  )
}
