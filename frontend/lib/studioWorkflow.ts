// These numbers also appear in project links and survive a version switch.
export const stage = { song: 1, plan: 2, characters: 3, generate: 4, export: 5, social: 6 } as const;

export function nextStep(active: number, hasPlan: boolean, canPlan: boolean, canExport: boolean, canShare = false) {
  switch (active) {
    case stage.song: return canPlan ? stage.plan : null;
    case stage.plan: return hasPlan ? stage.characters : null;
    // The optional cast editor is also accessible before planning.
    case stage.characters: return hasPlan ? stage.generate : canPlan ? stage.plan : stage.song;
    case stage.generate: return canExport ? stage.export : null;
    case stage.export: return canShare ? stage.social : null;
    default: return null;
  }
}
