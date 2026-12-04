// Copied from Dataslope (playgroundShared.tsx, DataslopeRunOverlay): the
// wave/glow overlay shown while a run is in flight. The class names are the
// ones runOverlayAnimations.css and playground.css style.
export function RunOverlay({ running }: { running: boolean }) {
  return (
    <div className={`dataslope-run-overlay${running ? " active" : ""}`} aria-hidden="true">
      <div className="dataslope-glow" />
      <svg className="dataslope-waves" viewBox="0 0 240 40" preserveAspectRatio="none">
        <path
          className="dataslope-wave dataslope-wave--back"
          d="M0 26 C 20 14, 40 14, 60 26 S 100 38, 120 26 S 160 14, 180 26 S 220 38, 240 26 S 280 14, 300 26 S 340 38, 360 26 S 400 14, 420 26 S 460 38, 480 26 L 480 40 L 0 40 Z"
        />
        <path
          className="dataslope-wave dataslope-wave--front"
          d="M0 30 C 20 20, 40 20, 60 30 S 100 40, 120 30 S 160 20, 180 30 S 220 40, 240 30 S 280 20, 300 30 S 340 40, 360 30 S 400 20, 420 30 S 460 40, 480 30 L 480 40 L 0 40 Z"
        />
      </svg>
      <div className="dataslope-stream" />
    </div>
  );
}
