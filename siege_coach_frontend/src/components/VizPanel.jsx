import { useState } from 'react'
import EChart from './charts/EChart.jsx'
import TileRow from './charts/TileRow.jsx'
import RankCard from './charts/RankCard.jsx'
import DataTable from './charts/DataTable.jsx'
import RoundTabs from './charts/RoundTabs.jsx'
import RateComparison from './charts/RateComparison.jsx'
import MatchReplayLaunch from './charts/MatchReplayLaunch.jsx'
import EmptyCard from './charts/EmptyCard.jsx'
import ComparePanel from './charts/ComparePanel.jsx'
import MatchReplayView from './MatchReplayView.jsx'
import SourceBadge from './SourceBadge.jsx'

export const RENDERERS = {
  radar: EChart,
  bars: EChart,
  line: EChart,
  spray: EChart,
  tiles: TileRow,
  rank: RankCard,
  table: DataTable,
  'round-tabs': RoundTabs,
  'rate-comparison': RateComparison,
  'match-replay-launch': MatchReplayLaunch,
  empty: EmptyCard,
  compare: ComparePanel,
}

export default function VizPanel({ spec, onAsk }) {
  const [openReplay, setOpenReplay] = useState(null)
  const [prevSpec, setPrevSpec] = useState(spec)
  if (spec !== prevSpec) {
    setPrevSpec(spec)
    setOpenReplay(null)
  }

  if (openReplay) {
    return (
      <MatchReplayView
        matchId={openReplay.matchId}
        map={openReplay.map}
        roundsCount={openReplay.roundsCount}
        focalUsername={openReplay.focalUsername}
        initialRoundNumber={openReplay.roundNumber ?? 0}
        clip={openReplay.clip ?? null}
        onBack={() => setOpenReplay(null)}
      />
    )
  }

  if (!spec) {
    return (
      <div className="viz-empty rajdhani">Ask something to see visuals</div>
    )
  }
  return (
    <>
      <p className="rajdhani viz-header">{spec.title}</p>
      <SourceBadge source={spec.source} />
      <div className="viz-grid">
        {spec.cards.map((card, i) => {
          const Renderer = RENDERERS[card.kind]
          const spanBoth = card.wide || spec.cards.length === 1 ||
            (i === spec.cards.length - 1 && i % 2 === 0)
          return (
            <div key={i} className={`viz-card ${spanBoth ? 'viz-card-wide' : ''}`}>
              {card.title && (
                <p className="rajdhani card-title">
                  {card.titleIcon && <img className="card-title-icon" src={card.titleIcon} alt="" />}
                  {card.title}
                  {card.badge && (
                    <span className={`card-badge card-badge-${card.badge.tone}`}>
                      {card.badge.text}
                    </span>
                  )}
                </p>
              )}
              <Renderer card={card} onOpenReplay={setOpenReplay} onAsk={onAsk} />
              {card.verdict && <p className="rajdhani card-verdict">{card.verdict}</p>}
            </div>
          )
        })}
      </div>
    </>
  )
}
