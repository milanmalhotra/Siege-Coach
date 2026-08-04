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

function formatValues(coneCalibration) {
  return [
    `mirror: ${coneCalibration.mirror},`,
    `offsetDeg: ${coneCalibration.offsetDeg},`,
  ].join('\n')
}

// Position calibration (rotation/scale/offset/mirror) was tuned live via this same panel and
// is now hardcoded in mapCalibration.js -- this panel is scoped to cone calibration only,
// which is the thing that still needs live tuning (the cone's yaw convention is independent
// of the position transform, see calibrateYawDeg's own comment for why).
export default function ReplayCalibrationPanel({ coneCalibration, onChange, onReset }) {
  function set(key) {
    return (value) => onChange({ ...coneCalibration, [key]: value })
  }

  function copyValues() {
    navigator.clipboard?.writeText(formatValues(coneCalibration)).catch(() => {})
  }

  return (
    <div className="replay-calibration-panel">
      <p className="rajdhani replay-calibration-title">Cone calibration (dev only)</p>
      <div className="replay-calibration-fields">
        {numberField('Offset (deg)', coneCalibration.offsetDeg, set('offsetDeg'), 1)}
        <label className="replay-calibration-field replay-calibration-checkbox">
          Mirror
          <input
            type="checkbox"
            checked={!!coneCalibration.mirror}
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
        rows={3}
        value={formatValues(coneCalibration)}
      />
    </div>
  )
}
