def merge_tokenized_segments(tokenized_segments, overlap, token_rate):
    """Trim both sides of each join and return a new flat token list.

    For compatibility, a zero trim keeps only the final segment.
    """
    trim = (overlap // 2) * token_rate
    last = len(tokenized_segments) - 1
    merged = []

    for index, segment in enumerate(tokenized_segments):
        start = trim if index else 0
        stop = None if index == last else -trim
        merged.extend(segment[start:stop])

    return merged
