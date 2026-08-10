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
    `mirror: ${calibration.mirror},`,
    `coneCalibration: { mirror: ${calibration.coneCalibration.mirror}, offsetDeg: ${calibration.coneCalibration.offsetDeg} },`,
  ].join('\n')
}

// Dev-only tool for live-tuning a new map's calibration while watching the same match in
// Ubisoft's in-game replay viewer -- removed once a map's values are confirmed (see Border's
// history: added in commit 7c7e398, removed in 0bf27c2). The focal-player z readout has no
// equivalent in that original panel -- it exists to pick floor z-boundaries by eye, watching
// the value change as the focal player is observed crossing a staircase in the replay.
export default function ReplayCalibrationPanel({ calibration, focalZ, onChange, onReset }) {
  function set(key) {
    return (value) => onChange({ ...calibration, [key]: value })
  }

  function setCone(key) {
    return (value) => onChange({
      ...calibration,
      coneCalibration: { ...calibration.coneCalibration, [key]: value },
    })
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
        {numberField('Cone offset (deg)', calibration.coneCalibration.offsetDeg, setCone('offsetDeg'), 1)}
        <label className="replay-calibration-field replay-calibration-checkbox">
          Cone mirror
          <input
            type="checkbox"
            checked={!!calibration.coneCalibration.mirror}
            onChange={(e) => setCone('mirror')(e.target.checked)}
          />
        </label>
      </div>
      <p className="mono replay-calibration-readout">
        Focal player z: {focalZ == null ? '--' : focalZ.toFixed(2)}
      </p>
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
        rows={7}
        value={formatValues(calibration)}
      />
    </div>
  )
}
