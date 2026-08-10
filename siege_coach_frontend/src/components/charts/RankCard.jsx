export default function RankCard({ card }) {
  return (
    <div className="rank-card">
      {card.iconUrl && <img className="rank-icon" src={card.iconUrl} alt="" />}
      <div className="rank-text">
        <p className="rajdhani rank-tier">{card.tier}</p>
        <p className="mono rank-points">{card.points}</p>
        {card.sub && <p className="rank-sub">{card.sub}</p>}
        {card.progress && (
          <div className="rank-progress">
            <div className="rate-bar-track rank-progress-track">
              <div className="rate-bar-fill rate-bar-fill-a" style={{ width: `${card.progress.progressPct}%` }} />
            </div>
            <p className="rank-progress-label">
              {card.progress.rpToNext} RP TO {card.progress.nextLabel}
            </p>
          </div>
        )}
      </div>
    </div>
  )
}
