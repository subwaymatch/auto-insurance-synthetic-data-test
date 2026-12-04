import { useId } from "react";

// The Lakefront sun-over-the-lake mark (the same paths the home page hero
// draws). Stands in for Dataslope's DiamondMark in the copied workbench.
const SKY =
  "M-1.68 0Q4.21 0 10.11 0Q16 0 21.89 0Q27.79 0 33.68 0L33.68 16Q27.79 13.86 21.89 16Q16 18.14 10.11 16Q4.21 13.86 -1.68 16Z";
const LAKE =
  "M-1.68 17.88Q4.21 15.73 10.11 17.88Q16 20.02 21.89 17.88Q27.79 15.73 33.68 17.88L33.68 23.77Q27.79 21.62 21.89 23.77Q16 25.91 10.11 23.77Q4.21 21.62 -1.68 23.77ZM-1.68 25.64Q4.21 23.5 10.11 25.64Q16 27.79 21.89 25.64Q27.79 23.5 33.68 25.64L33.68 33Q27.79 33 21.89 33Q16 33 10.11 33Q4.21 33 -1.68 33Z";

export function LakefrontMark({ size = 44, label }: { size?: number; label?: string }) {
  const clip = `lf-mark-${useId().replace(/:/g, "")}`;
  return (
    <svg
      className="lakefront-mark"
      viewBox="0 0 32 32"
      width={size}
      height={size}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      <defs>
        <clipPath id={clip}>
          <circle cx="16" cy="16" r="15" />
        </clipPath>
      </defs>
      <g clipPath={`url(#${clip})`}>
        <path className="lakefront-mark-sky" d={SKY} />
        <path className="lakefront-mark-lake" d={LAKE} />
      </g>
    </svg>
  );
}
