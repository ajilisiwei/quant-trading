import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

/** className 合并 + tailwind 冲突解决 */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
