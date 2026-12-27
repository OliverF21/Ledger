/** +5.7% or −5.7%, with the typographic minus the rest of the app uses. Nothing in front of 0.0%. */
export function signedPct(n: number): string {
  const text = Math.abs(n).toFixed(1)
  return `${text === '0.0' ? '' : n < 0 ? '−' : '+'}${text}%`
}
