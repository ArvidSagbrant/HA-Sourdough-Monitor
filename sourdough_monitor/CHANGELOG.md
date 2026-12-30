# Changelog

## 0.14.0

- Adjust the 100% baseline once when the dough settles in the first 30 minutes. Keep the adjusted baseline across restarts.
- Add a fermentation tab with recent measurements, a projected growth curve, and estimated times to reach 50% rise, doubling, or a custom target.
- Preserve in-progress monitoring data when a frame fails to save, and keep timelapse media linked to the correct bake.

## 0.13.1

- Round dough and starter ingredient weights to the nearest gram by default, with an option to show decimals.

## 0.13.0

- Add stiff starter feeding presets for 1:2:1, 1:4:2, and 1:5:3.
- Show hydration after feeding based on the hydration of the existing starter.

## 0.12.0

- Add dough and starter feeding calculators with baker’s percentages, dough-size presets, and custom flour blends.

## 0.11.0

- Open the active bake by default and put the next phase beside the current stage.
- Add a collapsible timeline and journal sections, with save feedback next to the relevant action.
- Preserve unsaved journal edits when recording phases and ignore stale responses when switching bakes.
- Preview detection with the current image region before saving and move fine-tuning into advanced settings.

## 0.10.0

- Added manual date-and-time controls for all six bake phases, including timezone-aware backend validation.
- Added six MQTT Discovery buttons for recording bake phases on the active bake directly from Home Assistant.

## 0.9.2

- Added configurable `error`, `info`, and `debug` logging with normal lifecycle events at the default `info` level.

## 0.9.1

- Added automatic retry of transient RTSP frame failures.
- Camera timeouts now keep the monitoring session active without noisy tracebacks.
- RTSP timeout errors no longer expose the authenticated camera URL in logs.
- Added configurable camera timeout and retry counts.

## 0.9.0

- Added a Home Assistant temperature-sensor selector to every bake.
- Added a persistent default temperature sensor that is automatically assigned to new bakes.
- Live sensor temperature now replaces the manual bulk-temperature display when a sensor is selected.
- Temperature readings are stored together with monitoring measurements, including min, average, and max summaries.
- Added a prominent current-stage indicator, timestamped phase controls, and a stage history for every bake.
- Added current bake stage and stage-change time to the active-bake MQTT attributes.

## 0.8.0

- Added solid black backgrounds behind OpenCV overlay labels for consistent text contrast.
- Added black outlines behind ROI, detection, candidate, and search-boundary lines so they remain visible on both light and dark images.

## 0.7.0

- Added photo uploads to each bake, with optional captions and support for multiple process photos.
- Added a featured final-loaf photo and a responsive bake gallery.
- Added controls to promote another photo or permanently remove a photo.

## 0.6.0

- Active monitoring sessions now resume automatically after an add-on or Home Assistant restart.
- Session timing, baseline, frame numbering, detection history, and keyframe tracking are preserved.
- Sessions stopped deliberately remain stopped after a restart.

## 0.5.0

- Added camera preview zoom up to 800% using toolbar buttons, the mouse wheel, or pinch gestures.
- Added panning for precise ROI placement while zoomed in.
- Added a fit-to-image control and visible zoom level indicator.
- Kept ROI coordinates independent of the preview zoom level.

## 0.4.0

- Added an interactive OpenCV detection tuning lab with live visual feedback.
- Added persistent detection settings and configurable edge search bounds.
- Added protection against implausible edge jumps between measurements.

## 0.3.0

- Added the sourdough bake journal, camera measurements, keyframes, and timelapse generation.
