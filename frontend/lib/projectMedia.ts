import type { GenerationJob, Project, Scene } from "./types";

export function portraitCover(project: Project) {
  return project.characters?.find(c => c.project_id === project.id && c.reference_image_url)?.reference_image_url;
}

// Old portrait jobs can outlive a whole cast. Character IDs were reused, so
// keep the recovered files separate from all current character references.
export function archivedPortraits(projectId: number, jobs: GenerationJob[]) {
  const directory = `/storage/${projectId}/characters/`;
  const portraits = new Set<string>();
  for (const job of jobs) {
    const url = job.result_url;
    if (job.project_id !== projectId || job.status !== "completed" || job.job_type !== "image" || job.scene_id != null) continue;
    if (url?.startsWith(directory) && /^char_\d+_\d+\.(jpg|jpeg|webp|png)$/i.test(url.slice(directory.length))) {
      portraits.add(url);
    }
  }
  return [...portraits];
}

export function hasEarlierPlanMedia(scenes: Pick<Scene, "assets">[]) {
  return scenes.some(scene => scene.assets?.some(asset => {
    if (!asset.is_active || !asset.metadata_json?.includes("recovered_from")) return false;
    try { return JSON.parse(asset.metadata_json)?.recovered_from === "earlier_plan"; }
    catch { return false; }
  }));
}
