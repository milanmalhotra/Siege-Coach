export default function RankCard({ card }) {
  return (
    <div className="rank-card">
      {card.iconUrl && <img className="rank-icon" src={card.iconUrl} alt="" />}
      <div className="rank-text">
        <p className="rajdhani rank-tier">{card.tier}</p>
        <p className="mono rank-points">{card.points}</p>
        {card.sub && <p className="rank-sub">{card.sub}</p>}
      </div>
    </div>
  )
}
