// Hook feedback belongs to the original model turn. Flattening it would lose
// the marker that keeps it out of shared previews and derived messages.
export function isVisibleText(block) {
  return block?.type === 'text' && !block.umekoHookFeedback && typeof block.text === 'string';
}

export function visibleText(content) {
  if (typeof content === 'string') return content;
  return Array.isArray(content) ? content.filter(isVisibleText).map(block => block.text).join('\n') : '';
}
