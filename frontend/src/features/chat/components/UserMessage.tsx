/** A message the user sent, right-aligned in a blue bubble. */
export function UserMessage({ text }: { text: string }) {
  return (
    <div className="msg msg-user">
      <p className="bubble-user">{text}</p>
    </div>
  );
}
