"""
OpenCV Geometric Path Analysis & Tracing Accuracy Service.
Strict adherence to Project Nirmaan Rules:
- This module implements deterministic geometric contour and distance-transform analysis.
- It is NOT machine learning or AI. It measures path deviation from canonical templates.
"""

import cv2
import numpy as np
from typing import List, Dict, Tuple

class VisionTracker:
    def __init__(self, default_width: int = 500, default_height: int = 500):
        self.width = default_width
        self.height = default_height

    def _generate_template_mask(self, template_type: str, w: int, h: int) -> Tuple[np.ndarray, float]:
        """
        Generates binary mask of canonical template and its approximate perimeter / length.
        """
        mask = np.zeros((h, w), dtype=np.uint8)
        cx, cy = w // 2, h // 2

        if template_type == 'circle':
            radius = int(min(w, h) * 0.35)
            cv2.circle(mask, (cx, cy), radius, 255, thickness=4)
            approx_length = 2 * np.pi * radius

        elif template_type == 'square':
            side = int(min(w, h) * 0.6)
            pt1 = (cx - side // 2, cy - side // 2)
            pt2 = (cx + side // 2, cy + side // 2)
            cv2.rectangle(mask, pt1, pt2, 255, thickness=4)
            approx_length = 4 * side

        elif template_type == 'triangle':
            side = int(min(w, h) * 0.65)
            pt1 = (cx, int(cy - side * 0.55))
            pt2 = (int(cx - side * 0.5), int(cy + side * 0.45))
            pt3 = (int(cx + side * 0.5), int(cy + side * 0.45))
            pts = np.array([pt1, pt2, pt3], np.int32).reshape((-1, 1, 2))
            cv2.polylines(mask, [pts], isClosed=True, color=255, thickness=4)
            approx_length = 3 * side

        elif template_type == 'line':
            pt1 = (int(w * 0.15), cy)
            pt2 = (int(w * 0.85), cy)
            cv2.line(mask, pt1, pt2, 255, thickness=4)
            approx_length = int(w * 0.7)

        elif template_type == 'letter_A':
            # Simplified canonical letter A shape
            top = (cx, int(h * 0.2))
            bottom_left = (int(w * 0.25), int(h * 0.8))
            bottom_right = (int(w * 0.75), int(h * 0.8))
            cross_left = (int(w * 0.38), int(h * 0.55))
            cross_right = (int(w * 0.62), int(h * 0.55))
            cv2.line(mask, bottom_left, top, 255, thickness=4)
            cv2.line(mask, top, bottom_right, 255, thickness=4)
            cv2.line(mask, cross_left, cross_right, 255, thickness=4)
            approx_length = 2 * np.hypot(bottom_left[0] - top[0], bottom_left[1] - top[1]) + (cross_right[0] - cross_left[0])

        else: # Default fallback to circle
            radius = int(min(w, h) * 0.35)
            cv2.circle(mask, (cx, cy), radius, 255, thickness=4)
            approx_length = 2 * np.pi * radius

        return mask, approx_length

    def analyze_stroke(self, template_type: str, stroke_points: List[Dict[str, float]], width: int = 500, height: int = 500) -> Dict:
        """
        Analyzes child stroke points against canonical template using OpenCV distance transform.
        """
        if not stroke_points or len(stroke_points) < 3:
            return {
                "path_accuracy": 0.0,
                "mean_deviation_pixels": 999.0,
                "tolerance_coverage": 0.0,
                "smoothness_score": 0.0,
                "feedback_message": "Let's trace along the path!"
            }

        # 1. Create canonical template
        template_mask, approx_length = self._generate_template_mask(template_type, width, height)

        # 2. Compute Euclidean distance transform from template contour
        # Inverted: 0 at template pixels, positive distance elsewhere
        inverted_template = cv2.bitwise_not(template_mask)
        dist_transform = cv2.distanceTransform(inverted_template, cv2.DIST_L2, 5)

        # 3. Evaluate each stroke point
        distances = []
        clamped_points = []
        for pt in stroke_points:
            # Handle normalized (0..1) or absolute pixel coordinates
            px = int(pt['x'] * width if 0 <= pt['x'] <= 1 else pt['x'])
            py = int(pt['y'] * height if 0 <= pt['y'] <= 1 else pt['y'])
            px = max(0, min(width - 1, px))
            py = max(0, min(height - 1, py))
            clamped_points.append((px, py))

            d = float(dist_transform[py, px])
            distances.append(d)

        mean_deviation = float(np.mean(distances))
        max_acceptable_deviation = min(width, height) * 0.15 # ~75px tolerance margin
        corridor_tolerance = 25.0 # within 25px is considered strictly on path

        # Percentage of points inside the 25px corridor
        points_in_corridor = sum(1 for d in distances if d <= corridor_tolerance)
        tolerance_coverage = float(points_in_corridor / len(distances))

        # Stroke length estimate
        stroke_length = 0.0
        for i in range(1, len(clamped_points)):
            p1 = clamped_points[i - 1]
            p2 = clamped_points[i]
            stroke_length += float(np.hypot(p2[0] - p1[0], p2[1] - p1[1]))

        # Coverage ratio against canonical template length (capped at 1.0)
        coverage_ratio = min(1.0, stroke_length / max(1.0, approx_length * 0.6))

        # Calculate normalized path accuracy (0.0 to 1.0)
        # Higher score for points close to path + sufficient stroke coverage
        accuracy_raw = (1.0 - min(1.0, mean_deviation / max_acceptable_deviation)) * 0.6 + tolerance_coverage * 0.4
        final_accuracy = round(float(max(0.0, min(1.0, accuracy_raw * coverage_ratio))), 2)

        # Smoothness: ratio of distance traveled vs sum of absolute step vector angle changes
        angle_diffs = []
        for i in range(2, len(clamped_points)):
            v1 = np.array(clamped_points[i - 1]) - np.array(clamped_points[i - 2])
            v2 = np.array(clamped_points[i]) - np.array(clamped_points[i - 1])
            norm1 = np.linalg.norm(v1)
            norm2 = np.linalg.norm(v2)
            if norm1 > 2 and norm2 > 2:
                cos_theta = np.dot(v1, v2) / (norm1 * norm2)
                cos_theta = np.clip(cos_theta, -1.0, 1.0)
                angle_diffs.append(np.arccos(cos_theta))

        smoothness = 1.0
        if angle_diffs:
            mean_angle_change = float(np.mean(angle_diffs))
            smoothness = round(float(max(0.0, 1.0 - (mean_angle_change / np.pi))), 2)

        # Friendly, non-shaming feedback according to Brand Guidelines
        if final_accuracy >= 0.80:
            feedback = "Wonderful tracing! Very steady and right on the line."
        elif final_accuracy >= 0.60:
            feedback = "Good work! You are following the path nicely."
        else:
            feedback = "Nice effort! Try tracing a little slower along the lines."

        return {
            "path_accuracy": final_accuracy,
            "mean_deviation_pixels": round(mean_deviation, 1),
            "tolerance_coverage": round(tolerance_coverage, 2),
            "smoothness_score": smoothness,
            "feedback_message": feedback
        }

# Global singleton instance
vision_tracker = VisionTracker()
