// Draw the same overlay as organelle_trace.visualization.build_overlay.
//
// Open the background-corrected cell image (32-bit or 8-bit) as the active
// image, and pass the label map (track ids, 0 = background) as the second
// argument via the variables below. Default: only targetId is drawn. Set
// labelAll to true to number every cell when you are still choosing a target.
//
//   boundary = label minus Minimum(1 px), then Maximum twice
//   boundary to RGB, multiplied by green, Max-composited onto the base
//   base = Enhance Contrast saturated=0.35, gamma 0.60
//   target interior filled magenta; its number is the stable track id

labelAll = false;
targetId = 1;

base = getImageID();
// The label map must already be the other open image titled "labels".
selectWindow("labels");
run("32-bit");
run("Duplicate...", "title=work");
if (!labelAll && targetId > 0) {
    run("Macro...", "code=[v = (v==" + targetId + ") ? v : 0] stack");
}
run("Minimum...", "radius=1");
imageCalculator("Difference create", "work", "labels");
selectWindow("Result of work");
rename("edge");
setThreshold(1, 1e12);
run("Convert to Mask");
run("Maximum...", "radius=1");
run("Maximum...", "radius=1");
run("RGB Color");
run("Macro...", "code=[if (v>0) {r=0; g=255; b=0;}]");
selectImage(base);
run("Enhance Contrast...", "saturated=0.35");
run("Gamma...", "value=0.60");
run("RGB Color");
run("Max...", "image1=[" + getTitle() + "] image2=edge create");
// Magenta fill of the target is applied by the Python pipeline; repeat here
// if a binary mask titled "target" is open:
if (isOpen("target")) {
    selectWindow("target");
    run("RGB Color");
    run("Macro...", "code=[if (v>0) {r=255; g=35; b=210;}]");
    run("Max...", "image1=Result image2=target create");
}
