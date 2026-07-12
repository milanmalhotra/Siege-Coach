export default function FeedList({ card }) {
  return (
    <ol className="feed-list mono">
      {card.items.map((item, i) => (
        <li className="feed-item" key={i}>{item}</li>
      ))}
    </ol>
  )
}
