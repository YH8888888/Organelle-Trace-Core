// Headless overlay matching organelle_trace.visualization.build_overlay.
//
// Argument, fields separated by | :
//   base.tif|labels.tif|output.png|targetId|labelAll
//
// labelAll is the word true or false. targetId is the stable track id.
// false (the default) draws only that cell. true numbers every cell's outline.
//
//   base: Enhance Contrast saturated=0.35, apply the range, gamma 0.60, RGB
//   edge: label minus Minimum 1 px, then Maximum twice
//   edge painted with the Green LUT and max-composited
//   target interior filled magenta, then the green edge is composited again
//     so the outline stays on top of the fill

setBatchMode(true);
args = getArgument();
parts = split(args, "|");
if (parts.length < 3)
    exit("usage: base.tif|labels.tif|output.png|targetId|labelAll");
basePath = parts[0];
labelPath = parts[1];
outPath = parts[2];
targetId = 1;
labelAll = false;
if (parts.length > 3 && lengthOf(parts[3]) > 0)
    targetId = parseInt(parts[3]);
if (parts.length > 4 && parts[4] == "true")
    labelAll = true;

open(basePath);
rename("base");
run("Enhance Contrast...", "saturated=0.35");
getMinAndMax(dmin, dmax);
setMinAndMax(dmin, dmax);
run("8-bit");
run("Gamma...", "value=0.60");
run("RGB Color");

open(labelPath);
rename("labels");
run("32-bit");
run("Duplicate...", "title=keep");
if (!labelAll && targetId > 0) {
    selectWindow("keep");
    run("Macro...", "code=v=(v==" + targetId + ")*v");
}
selectWindow("keep");
run("Duplicate...", "title=eroded");
selectWindow("eroded");
run("Minimum...", "radius=1");
imageCalculator("Subtract create 32-bit", "keep", "eroded");
selectWindow("Result of keep");
rename("edge");
run("Macro...", "code=v=(v>0)*255");
run("8-bit");
run("Maximum...", "radius=1");
run("Maximum...", "radius=1");
run("Green");
run("RGB Color");

if (targetId > 0) {
    selectWindow("labels");
    run("Duplicate...", "title=target");
    selectWindow("target");
    run("Macro...", "code=v=(v==" + targetId + ")*255");
    run("8-bit");
    setThreshold(1, 255);
    run("Create Selection");
    selectWindow("base");
    run("Restore Selection");
    setForegroundColor(255, 35, 210);
    run("Fill");
    run("Select None");
    rename("filled");
} else {
    selectWindow("base");
    rename("filled");
}
selectWindow("filled");
imageCalculator("Max create", "filled", "edge");
selectWindow("Result of filled");
rename("final");
selectWindow("final");
if (targetId > 0) {
    selectWindow("target");
    setThreshold(1, 255);
    run("Create Selection");
    run("Set Measurements...", "centroid redirect=None decimal=3");
    run("Measure");
    cx = getResult("X", nResults - 1);
    cy = getResult("Y", nResults - 1);
    selectWindow("final");
    setColor(255, 230, 0);
    setFont("SansSerif", 28, "antialiased");
    drawString("" + targetId, cx - 8, cy - 14);
    drawLine(cx - 10, cy, cx + 10, cy);
    drawLine(cx, cy - 10, cx, cy + 10);
}
selectWindow("final");
saveAs("PNG", outPath);
eval("js", "java.lang.System.exit(0);");
