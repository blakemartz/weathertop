/**
 * The Weathertop lockup on live text, in the proportions scripts/brand.py draws it with:
 * - the mark (Lucide "mountain", ISC) is the cap height of the W (0.711em in Roboto, SF, Segoe UI and Arial alike)
 *   and stands on the baseline;
 * - its line is 0.13 x the cap height, the weight of the W's diagonals;
 * - the W's ink starts 0.36 x the cap height after the mark's (less the W's own side bearing, about 0.02em).
 */
export function Logo() {
  return (
    <span className="inline-flex items-baseline">
      <svg
        viewBox="0.6552 1.6552 22.6897 20.6897"
        className="mr-[0.236em] h-[0.711em] w-auto shrink-0"
        fill="none"
        stroke="currentColor"
        strokeWidth={2.6897}
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="m8 3 4 8 5-5 5 15H2L8 3z" />
      </svg>
      Weathertop
    </span>
  );
}
