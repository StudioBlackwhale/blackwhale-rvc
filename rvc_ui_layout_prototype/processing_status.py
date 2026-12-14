"""Read-only processing health, independent of buttons and signal amplitude."""


class ProcessingStatusTracker:
    LOADING_TIMEOUT = 120.0
    STARTING_TIMEOUT = 15.0

    def __init__(self):
        self.reset()

    def reset(self):
        self.failure = ""
        self.phase = None
        self.phase_since = 0.0
        self.stream = None
        self.last_output = 0
        self.last_input = 0
        self.last_progress_at = 0.0
        self.last_input_at = 0.0

    def fail(self, reason):
        self.failure = str(reason).strip() or "バックエンドの起動に失敗しました。"

    def observe(self, *, now, phase, stream=None, active=False,
                output_samples=0, input_samples=0, block_seconds=0.0):
        if self.failure:
            return "error", self.failure
        if phase != self.phase:
            previous = self.phase
            self.phase = phase
            self.phase_since = now
            if phase == "idle" and previous == "streaming":
                self.fail("オーディオストリームが予期せず終了しました。")
                return "error", self.failure
        if phase == "loading":
            if now - self.phase_since >= self.LOADING_TIMEOUT:
                return "stalled", "モデルの準備が120秒以上完了していません。読込処理の応答を確認できません。"
            return "loading", ""
        if phase == "starting":
            if now - self.phase_since >= self.STARTING_TIMEOUT:
                return "stalled", "オーディオストリームの開始が15秒以上完了していません。"
            return "starting", ""
        if phase != "streaming":
            return phase, ""
        if not active:
            self.fail("オーディオデバイスが切断されたか、ストリームが停止しました。")
            return "error", self.failure
        if stream is not self.stream or output_samples < self.last_output:
            self.stream = stream
            self.last_output = 0
            self.last_input = 0
            self.last_progress_at = now
            self.last_input_at = now
        if input_samples != self.last_input:
            self.last_input = input_samples
            self.last_input_at = now
        if output_samples > self.last_output:
            self.last_output = output_samples
            self.last_progress_at = now
        # Large user-selected blocks must not be mistaken for a stalled callback.
        timeout = max(5.0, 4.0 * block_seconds)
        if not self.last_output:
            timeout = max(10.0, 6.0 * block_seconds)
        if now - self.last_progress_at >= timeout:
            if input_samples <= output_samples and now - self.last_input_at >= timeout:
                return "stalled", "入力音声の受信が進んでいません。入力デバイスまたはオーディオ処理が応答していません。"
            return "stalled", "入力は受信していますが、変換済み音声が完成していません。前処理・推論または出力処理の応答を確認できません。"
        return ("running", "") if self.last_output else ("starting", "")
