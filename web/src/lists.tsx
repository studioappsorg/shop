/** Up, down: a list's order. */
export function Order({ n, of, name, move }: { n: number; of: number; name: string; move: (by: number) => void }) {
  return (
    <>
      <button type="button" class="icon-btn" aria-label={`Move ${name} up`} disabled={n === 0} onClick={() => move(-1)}>↑</button>
      <button type="button" class="icon-btn" aria-label={`Move ${name} down`} disabled={n === of - 1} onClick={() => move(1)}>↓</button>
    </>
  );
}

export function moved<T>(list: T[], n: number, by: number): T[] {
  const next = [...list];
  const [x] = next.splice(n, 1);
  next.splice(n + by, 0, x!);
  return next;
}
