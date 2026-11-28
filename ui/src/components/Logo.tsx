/**
 * The Weathertop lockup on live text, in the proportions scripts/brand.py draws it with:
 * - the mark is Lucide "mountain" (ISC) as drawn, at Lucide's own line weight (1.5 in its 24-unit box);
 * - its second peak is at the W's cap height (0.711em in Roboto, SF, Segoe UI and Arial alike) and its base on the
 *   baseline, so the box is 1.1818 x the cap height (0.840em) and the summit rises above the cap line;
 * - the name is set in the regular weight (400);
 * - the W's ink starts 0.36 x the cap height after the mark's (less the W's own side bearing, about 0.03em).
 */
export function Logo() {
  return (
    <span className="inline-flex items-baseline">
      <svg
        viewBox="1.25 2.25 21.5 19.5"
        className="mr-[0.226em] h-[0.840em] w-auto shrink-0"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.5}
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
