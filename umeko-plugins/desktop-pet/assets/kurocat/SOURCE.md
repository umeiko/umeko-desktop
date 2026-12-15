The transparent animated WebPs are canvas exports from the default black cat in
[qianyiai/KuroCat at 97bb22b](https://github.com/qianyiai/KuroCat/tree/97bb22b018258261e760a9103b24315905152ca4).
Copyright 2026 KuroCat Contributors. The upstream MIT license is included here.

The embedded 2D renderer in src/catEngine.ts was sampled at 336 × 352, with four
1/60-second simulation steps per frame and 40 frames per clip. Idle uses the
unmodified idle pose. Thinking uses setThinkingMode, working alternates A/J
key poses within the renderer, waiting uses triggerCuriousDemo, done uses
triggerHappyDemo and error uses triggerCrossDemo, following src/agentCompanion.ts.
Head and nose use applyRemotePet('head') and triggerBoopDemo. Only the black
cat's rendered frames are distributed. Keyboard poses are synthetic.

The two 10-frame typing clips use a fixed synthetic left/right key in the
upstream renderer (press on frame 0, release on frame 3). They represent
anonymous activity, not the key pressed. Each gaze atlas contains nine renders
of the same pose per frame, with eyeLookX/Y set to -1, 0 and +1. Tiles are
104 × 74 px, cropped at (104, 65) in the 336 × 352 source canvas and arranged
left to right, top to bottom for each frame. This preserves the original
pupil shape, expressions, and nose-poke crossing without a runtime web view.
