/** A value axis from 0 with at least 15% of free space above the highest value, and round numbers for its lines. */
export function axis(highest: number, lines = 5) {
  const top = highest > 0 ? highest * 1.15 : 1;
  const rough = top / lines;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough)!;
  const ticks = Array.from({ length: Math.floor(top / step + 1e-9) + 1 }, (_, i) => Number((i * step).toPrecision(12)));
  return { top, ticks };
}
