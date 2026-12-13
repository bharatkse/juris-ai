import { featureBackends } from "@/config/feature-backends";
import { httpMatterRepository } from "@/features/matters/adapters/http";
import { createLocalMatterRepository } from "@/features/matters/adapters/local";
import type { MatterRepository } from "@/features/matters/types";

export function getMatterRepository(userId?: string): MatterRepository {
  if (featureBackends.matters === "local") {
    if (!userId) {
      throw new Error("A signed-in user is required for device matters.");
    }
    return createLocalMatterRepository(userId);
  }
  return httpMatterRepository;
}
