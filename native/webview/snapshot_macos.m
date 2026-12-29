// Qt's macOS WebView exposes the WKWebView itself as its child QWindow's winId.
// Snapshot only that view. Never capture the host window or ask for screen access.
#import <WebKit/WebKit.h>

typedef void (*SnapshotReady)(uint64_t, const void *, size_t, size_t);

int umeko_web_snapshot(void *handle, uint64_t token, SnapshotReady ready) {
    WKWebView *view = (__bridge WKWebView *)handle;
    if (![NSThread isMainThread] || ![view isKindOfClass:WKWebView.class] ||
        !view.window || view.isHiddenOrHasHiddenAncestor || view.loading) return 0;

    WKSnapshotConfiguration *config = [WKSnapshotConfiguration new];
    config.afterScreenUpdates = YES;
    config.rect = view.bounds;
    [view takeSnapshotWithConfiguration:config completionHandler:^(NSImage *image, NSError *error) {
        CGImageRef frame = [image CGImageForProposedRect:NULL context:nil hints:nil];
        size_t w = frame ? CGImageGetWidth(frame) : 0;
        size_t h = frame ? CGImageGetHeight(frame) : 0;
        if (error || !w || !h || w > 16000000 / h) {
            ready(token, NULL, 0, 0);
            return;
        }

        CGColorSpaceRef color = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
        CGContextRef ctx = CGBitmapContextCreate(NULL, w, h, 8, 4*w, color,
            kCGImageAlphaPremultipliedFirst | kCGBitmapByteOrder32Little);
        CGColorSpaceRelease(color);
        if (!ctx) {
            ready(token, NULL, 0, 0);
            return;
        }
        CGContextDrawImage(ctx, CGRectMake(0, 0, w, h), frame);
        ready(token, CGBitmapContextGetData(ctx), w, h);
        CGContextRelease(ctx);
    }];
    return 1;
}
