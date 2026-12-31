package xyz.easydrop.receive;

import java.io.IOException;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.UUID;
import java.util.concurrent.*;

// Preserve the original multipart stream, even when a block ends inside a file header.
final class ChunkUpload extends OutputStream {
    private static final int BLOCK = 4 * 1024 * 1024;
    private static final int LANES = 4;
    private final ExecutorService workers = Executors.newFixedThreadPool(LANES);
    private final CompletionService<byte[]> completed = new ExecutorCompletionService<>(workers);
    private byte[] buffer = new byte[BLOCK];
    private int pending;
    private final String endpoint, key;
    private final String id = UUID.randomUUID().toString();
    final String boundary = "----EasyDrop" + id;
    private int used;
    private long offset;

    ChunkUpload(String endpoint, String key) {
        this.endpoint = endpoint;
        this.key = key;
    }

    @Override public void write(int value) throws IOException {
        if (used == buffer.length) sendBlock();
        buffer[used++] = (byte)value;
    }

    @Override public void write(byte[] bytes, int start, int length) throws IOException {
        while (length > 0) {
            if (used == buffer.length) sendBlock();
            int n = Math.min(length, buffer.length - used);
            System.arraycopy(bytes, start, buffer, used, n);
            used += n;
            start += n;
            length -= n;
        }
    }

    private String url(long start) {
        return "/chunks/" + id + "?parallel=true&offset=" + start;
    }

    private byte[] awaitBlock() throws IOException {
        try {
            byte[] done = completed.take().get();
            pending--;
            return done;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IOException("发送已中断", e);
        } catch (ExecutionException e) {
            throw new IOException(e.getCause().getMessage(), e.getCause());
        }
    }

    private void submitBlock() {
        byte[] bytes = buffer;
        int length = used;
        String suffix = url(offset);
        completed.submit(() -> {
            post(suffix, bytes, length, true);
            return bytes;
        });
        pending++;
        offset += length;
        used = 0;
    }

    private void sendBlock() throws IOException {
        submitBlock();
        // Reuse whichever buffer finishes first. At most four blocks are in memory.
        buffer = pending == LANES ? awaitBlock() : new byte[BLOCK];
    }

    // Explicit finish: closing after a read error must never publish a partial batch.
    void finish(int count) throws IOException {
        if (offset == 0) {
            post("", buffer, used, false);
        } else {
            if (used > 0) submitBlock();
            while (pending > 0) awaitBlock();
            post(url(offset) + "&count=" + count, buffer, 0, true);
        }
    }

    @Override public void close() {
        workers.shutdownNow();
    }

    private void post(String suffix, byte[] bytes, int length, boolean retryable) throws IOException {
        for (int attempt = 0; ; attempt++) {
            int code;
            try {
                code = request(suffix, bytes, length);
            } catch (IOException e) {
                if (!retryable || attempt == 3) throw e;
                code = -1;
            }
            if (code == 200) return;
            if (code == 401) throw new IOException("发送密钥无效，请重新配置");
            if (code == 413) throw new IOException("文件超过大小限制");
            if (code == 404) throw new IOException("请更新 EasyDrop 服务端");
            if (!retryable || attempt == 3 || (code > 0 && code < 500 && code != 408 && code != 429))
                throw new IOException("服务器返回 " + code);
            try {
                Thread.sleep(1000L << attempt);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new IOException("发送已中断", e);
            }
        }
    }

    private int request(String suffix, byte[] bytes, int length) throws IOException {
        HttpURLConnection c = (HttpURLConnection)new URL(endpoint + suffix).openConnection();
        try {
            c.setInstanceFollowRedirects(false);
            c.setDoOutput(true);
            c.setRequestMethod("POST");
            c.setConnectTimeout(15000);
            c.setReadTimeout(120000);
            c.setFixedLengthStreamingMode(length);
            c.setRequestProperty("Content-Type", suffix.isEmpty()
                ? "multipart/form-data; boundary=" + boundary : "application/octet-stream");
            c.setRequestProperty("X-EasyDrop-Key", key);
            c.setRequestProperty("User-Agent", "EasyDrop-Android/1.5");
            try (OutputStream out = c.getOutputStream()) {
                out.write(bytes, 0, length);
            }
            return c.getResponseCode();
        } finally {
            c.disconnect();
        }
    }
}
