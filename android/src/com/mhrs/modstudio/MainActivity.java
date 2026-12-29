package com.mhrs.modstudio;

import android.app.Activity;
import android.content.ContentValues;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Base64;
import android.util.Log;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.HttpURLConnection;
import java.net.Socket;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.Charset;
import java.util.Map;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * MHRise 模型工坊 —— 离线 WebView 外壳。
 * 启动 App 内的便携 Python（pyport）运行原始 modstudio 后端，WebView 连接本机 127.0.0.1:8765。
 */
public class MainActivity extends Activity {
    private static final String TAG = "MHRStudio";
    private static final int PORT = 8765;
    private static final int REQ_FILE = 1001;
    private static final int REQ_NATIVE_FILE = 1002;
    private static final String RUNTIME_VERSION = "v3.5.0";

    private WebView web;
    private ValueCallback<Uri[]> fileCallback;
    private volatile byte[] pendingNativeFile;
    private volatile String pendingNativeName;
    private volatile byte[] nativeResult;
    private Process serverProcess;
    private String rtDir;
    private AssetServer assetServer;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        rtDir = getFilesDir().getAbsolutePath() + "/runtime";

        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(true);
        s.setAllowContentAccess(true);
        try {
            s.setAllowFileAccessFromFileURLs(true);
            s.setAllowUniversalAccessFromFileURLs(true);
        } catch (Throwable ignored) {
        }
        try {
            s.setMediaPlaybackRequiresUserGesture(false);
        } catch (Throwable ignored) {
        }
        s.setDatabaseEnabled(true);
        s.setCacheMode(android.webkit.WebSettings.LOAD_NO_CACHE);

        web.setWebViewClient(new WebViewClient());
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (fileCallback != null) {
                    fileCallback.onReceiveValue(null);
                }
                fileCallback = callback;
                try {
                    Intent i = params.createIntent();
                    i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                    startActivityForResult(Intent.createChooser(i, "选择文件"), REQ_FILE);
                    return true;
                } catch (Throwable t) {
                    fileCallback = null;
                    Log.e(TAG, "file chooser failed", t);
                    return false;
                }
            }
        });
        web.addJavascriptInterface(new Bridge(), "MHRSApp");
        setContentView(web);
        clearAppCachesOnLaunch();
        setTitle("MHRise 模型工坊");
        try {
            assetServer = new AssetServer();
            assetServer.start();
            web.loadUrl("http://127.0.0.1:" + assetServer.getPort() + "/index.html");
        } catch (Throwable t) {
            Log.e(TAG, "asset server failed", t);
            web.loadUrl("file:///android_asset/boot.html");
        }

        startServerThread();
    }

    private void clearAppCachesOnLaunch() {
        try {
            // App 反复导入模型/贴图时 WebView 会积累大量 HTTP 缓存；启动时清理，避免占用膨胀到数 GB。
            web.clearCache(true);
            web.clearHistory();
            android.webkit.WebStorage.getInstance().deleteAllData();
            android.webkit.CookieManager.getInstance().removeAllCookies(null);
            File cacheDir = getCacheDir();
            if (cacheDir != null) {
                deleteTree(cacheDir);
                cacheDir.mkdirs();
            }
            File extCache = getExternalCacheDir();
            if (extCache != null) {
                deleteTree(extCache);
                extCache.mkdirs();
            }
            File log = new File(getFilesDir(), "server.log");
            if (log.exists() && log.length() > 2 * 1024 * 1024) {
                try { new java.io.FileOutputStream(log, false).close(); } catch (Throwable ignored) {}
            }
        } catch (Throwable t) {
            Log.e(TAG, "cache cleanup failed", t);
        }
    }

    private void startServerThread() {
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    if (!portOpen(PORT)) {
                        File ready = new File(rtDir, ".ready-" + RUNTIME_VERSION);
                        if (!ready.exists() || !new File(rtDir, "modstudio/server.py").exists()) {
                            setEngineStatus("首次启动：正在解压运行环境…");
                            prepareRuntime();
                        }
                        setEngineStatus("正在启动编辑引擎…");
                        startServer();
                    }
                    boolean ok = waitPort(PORT, 45000);
                    final boolean started = ok;
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            if (started) {
                                web.evaluateJavascript("window.__engineReadyNow && window.__engineReadyNow()", null);
                            } else {
                                showErrorWithLog("引擎启动失败");
                            }
                        }
                    });
                } catch (Throwable t) {
                    Log.e(TAG, "startup failed", t);
                    final String msg = String.valueOf(t);
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            showErrorWithLog("启动失败：" + msg);
                        }
                    });
                }
            }
        }, "mhrs-server-start").start();
    }

    private void prepareRuntime() throws IOException {
        String root = rtDir;
        File dir = new File(root);
        if (dir.exists()) {
            deleteTree(dir);
        }
        dir.mkdirs();
        InputStream in = getAssets().open("pyroot.zip");
        ZipInputStream zis = new ZipInputStream(new BufferedInputStream(in, 65536));
        byte[] buf = new byte[65536];
        try {
            ZipEntry e;
            while ((e = zis.getNextEntry()) != null) {
                File out = new File(root, e.getName());
                if (e.isDirectory()) {
                    out.mkdirs();
                } else {
                    File parent = out.getParentFile();
                    if (parent != null && !parent.exists()) parent.mkdirs();
                    FileOutputStream fos = new FileOutputStream(out);
                    try {
                        int n;
                        while ((n = zis.read(buf)) > 0) fos.write(buf, 0, n);
                    } finally {
                        fos.close();
                    }
                }
                zis.closeEntry();
            }
        } finally {
            zis.close();
        }
        markExecutable(new File(rtDir, "usr/bin/python3.14"));
        normalizeLibraryNames(new File(rtDir, "usr/lib"));
        for (String d : new String[]{"dev", "proc", "sys", "tmp", "root"}) {
            new File(rtDir, d).mkdirs();
        }
        File marker = new File(rtDir, ".ready-" + RUNTIME_VERSION);
        FileOutputStream mf = new FileOutputStream(marker);
        try {
            mf.write("ok".getBytes(Charset.forName("UTF-8")));
        } finally {
            mf.close();
        }
    }

    private static void markExecutable(File f) {
        if (f.exists()) f.setExecutable(true, false);
    }

    private static void normalizeLibraryNames(File dir) {
        File[] files = dir.listFiles();
        if (files == null) return;
        for (File f : files) {
            String name = f.getName();
            String trimmed = name.trim();
            if (!name.equals(trimmed)) {
                File target = new File(dir, trimmed);
                if (!target.exists()) f.renameTo(target);
            }
        }
    }

    private void appendLog(String text) {
        try {
            FileOutputStream fos = new FileOutputStream(new File(getFilesDir(), "server.log"), true);
            try {
                fos.write((text + "\n").getBytes(Charset.forName("UTF-8")));
            } finally {
                fos.close();
            }
        } catch (Throwable ignored) {
        }
    }

    private void setEngineStatus(final String text) {
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                try {
                    web.evaluateJavascript(
                            "window.__setEngineStatus && window.__setEngineStatus(" + jsString(text) + ")",
                            null);
                } catch (Throwable ignored) {
                }
            }
        });
    }

    private static void deleteTree(File f) {
        File[] children = f.listFiles();
        if (children != null) {
            for (File c : children) deleteTree(c);
        }
        f.delete();
    }

    private void startServer() throws IOException {
        File log = new File(getFilesDir(), "server.log");
        String prefix = rtDir + "/usr";
        String python = prefix + "/bin/python3.14";

        appendLog("=== ModStudio start " + new java.util.Date() + " ===");
        appendLog("python=" + new File(python).exists()
                + " libpython=" + new File(prefix, "lib/libpython3.14.so").exists()
                + " numpy=" + new File(prefix, "lib/python3.14/site-packages/numpy").exists());
        try {
            ProcessBuilder db = new ProcessBuilder(python, "-c",
                    "import sys,numpy;print('python',sys.version.split()[0],'numpy',numpy.__version__)");
            configurePythonEnv(db, prefix);
            db.directory(new File(rtDir));
            db.redirectErrorStream(true);
            db.redirectOutput(ProcessBuilder.Redirect.appendTo(log));
            Process dp = db.start();
            int code = dp.waitFor();
            appendLog("python/numpy preflight exit=" + code);
        } catch (Throwable t) {
            appendLog("python/numpy preflight failed: " + t);
        }

        ProcessBuilder pb = new ProcessBuilder(python, "-u", rtDir + "/modstudio/server.py");
        configurePythonEnv(pb, prefix);
        appendLog("server command=" + pb.command());
        pb.directory(new File(rtDir));
        pb.redirectErrorStream(true);
        pb.redirectOutput(ProcessBuilder.Redirect.appendTo(log));
        serverProcess = pb.start();
    }

    private void configurePythonEnv(ProcessBuilder pb, String prefix) {
        Map<String, String> env = pb.environment();
        env.put("LD_LIBRARY_PATH", prefix + "/lib");
        env.put("PYTHONHOME", prefix);
        env.put("PYTHONPATH", prefix + "/lib/python3.14/site-packages");
        env.put("HOME", rtDir + "/root");
        env.put("TMPDIR", rtDir + "/tmp");
        env.put("MODSTUDIO_PORT", String.valueOf(PORT));
        env.put("PYTHONUNBUFFERED", "1");
        env.put("PYTHONNOUSERSITE", "1");
    }

    /**
     * 用 tawcroot（proot 层）启动 glibc Python：Android 的 seccomp 会拦截
     * rseq / set_robust_list 等 syscall 并给裸进程发 SIGSYS(159)，必须经
     * DSH 同款的 tawcroot 运行时转发。
     */
    private ProcessBuilder tawcrootBuilder(String tool, File log, String... guestArgs) {
        java.util.List<String> cmd = new java.util.ArrayList<String>();
        cmd.add(tool);
        cmd.add("-s");
        cmd.add("-r");
        cmd.add(rtDir);
        cmd.add("-b");
        cmd.add("/dev:/dev");
        cmd.add("-b");
        cmd.add("/proc:/proc");
        cmd.add("-b");
        cmd.add("/sys:/sys");
        cmd.add("--");
        cmd.add("/pyport/lib/ld-linux-aarch64.so.1");
        cmd.add("--library-path");
        cmd.add("/pyport/lib");
        cmd.add("--inhibit-cache");
        for (String a : guestArgs) cmd.add(a);
        ProcessBuilder pb = new ProcessBuilder(cmd);
        pb.directory(new File(rtDir));
        pb.redirectErrorStream(true);
        pb.redirectOutput(ProcessBuilder.Redirect.appendTo(log));
        Map<String, String> env = pb.environment();
        env.put("PYTHONHOME", "/pyport");
        env.put("PYTHONPATH", "/pyport/lib/python3.12/site-packages");
        env.put("LD_LIBRARY_PATH", "/pyport/lib");
        env.put("HOME", "/root");
        env.put("TMPDIR", "/tmp");
        env.put("MODSTUDIO_PORT", String.valueOf(PORT));
        env.put("PYTHONUNBUFFERED", "1");
        env.put("GLIBC_TUNABLES", "glibc.pthread.rseq=0");
        return pb;
    }

    private static boolean portOpen(int port) {
        Socket socket = new Socket();
        try {
            socket.connect(new InetSocketAddress("127.0.0.1", port), 300);
            return true;
        } catch (Throwable t) {
            return false;
        } finally {
            try {
                socket.close();
            } catch (Throwable ignored) {
            }
        }
    }

    private boolean waitPort(int port, long timeoutMs) throws InterruptedException {
        long end = System.currentTimeMillis() + timeoutMs;
        while (System.currentTimeMillis() < end) {
            if (portOpen(port)) return true;
            if (serverProcess != null) {
                try {
                    int code = serverProcess.exitValue();
                    appendLog("server process exited early, code=" + code);
                    return false;
                } catch (IllegalThreadStateException alive) {
                }
            }
            Thread.sleep(400);
        }
        return false;
    }

    private void showErrorWithLog(String message) {
        String logTail = "";
        String saved = "";
        try {
            File log = new File(getFilesDir(), "server.log");
            if (log.exists()) {
                java.io.FileInputStream fis = new java.io.FileInputStream(log);
                java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream();
                byte[] tmp = new byte[8192];
                int n;
                while ((n = fis.read(tmp)) > 0) bos.write(tmp, 0, n);
                fis.close();
                byte[] all = bos.toByteArray();
                int start = Math.max(0, all.length - 6000);
                logTail = new String(all, start, all.length - start, Charset.forName("UTF-8"));
                try {
                    String p = saveToDownloads("modstudio-server.log", all);
                    saved = "\n日志已保存到：" + p;
                } catch (Throwable ignored) {
                }
            }
        } catch (Throwable ignored) {
        }
        injectEngineError(message + saved + (logTail.isEmpty() ? "" : "\n\n--- server.log ---\n" + logTail));
    }

    private static String jsString(String s) {
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '\\') sb.append("\\\\");
            else if (c == '"') sb.append("\\\"");
            else if (c == '\n') sb.append("\\n");
            else if (c == '\r') sb.append("\\r");
            else if (c == '\t') sb.append("\\t");
            else if (c < ' ' || c == '\u2028' || c == '\u2029') sb.append(' ');
            else sb.append(c);
        }
        return sb.append('"').toString();
    }

    private void injectEngineError(String message) {
        try {
            Toast.makeText(MainActivity.this, "编辑引擎启动失败，详见日志", Toast.LENGTH_LONG).show();
        } catch (Throwable ignored) {
        }
        String js = "window.__showEngineError && window.__showEngineError(" + jsString(message) + ")";
        try {
            web.evaluateJavascript(js, null);
        } catch (Throwable ignored) {
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_NATIVE_FILE) {
            handleNativeFileResult(resultCode, data);
            super.onActivityResult(requestCode, resultCode, data);
            return;
        }
        if (requestCode == REQ_FILE && fileCallback != null) {
            Uri[] result = null;
            if (resultCode == RESULT_OK && data != null) {
                result = WebChromeClient.FileChooserParams.parseResult(resultCode, data);
                if (result == null || result.length == 0) {
                    Uri u = data.getData();
                    if (u != null) result = new Uri[]{u};
                }
            }
            fileCallback.onReceiveValue(result);
            fileCallback = null;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    // ---- 原生文件选择：不依赖 WebView 的 input[type=file]，选中后直接上传后端 ----
    private void openNativePicker() {
        try {
            Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            i.addCategory(Intent.CATEGORY_OPENABLE);
            i.setType("*/*");
            startActivityForResult(Intent.createChooser(i, "选择模型文件"), REQ_NATIVE_FILE);
        } catch (Throwable t) {
            setNativeError("无法打开文件选择器：" + t);
        }
    }

    private void setNativeError(String message) {
        String esc = String.valueOf(message).replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", " ");
        nativeResult = ("{\"error\":\"" + esc + "\"}").getBytes(Charset.forName("UTF-8"));
        notifyNativeReady();
    }

    private void notifyNativeReady() {
        runOnUiThread(new Runnable() {
            public void run() {
                try {
                    web.evaluateJavascript("window.__nativeImportReady && window.__nativeImportReady()", null);
                } catch (Throwable ignored) {
                }
            }
        });
    }

    private void handleNativeFileResult(int resultCode, Intent data) {
        if (resultCode != RESULT_OK || data == null || data.getData() == null) {
            setNativeError("未选择文件");
            return;
        }
        final Uri uri = data.getData();
        new Thread(new Runnable() {
            public void run() {
                try {
                    InputStream in = getContentResolver().openInputStream(uri);
                    if (in == null) throw new IOException("无法打开所选文件");
                    ByteArrayOutputStream bos = new ByteArrayOutputStream();
                    byte[] buf = new byte[65536];
                    int n;
                    while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
                    in.close();
                    byte[] bytes = bos.toByteArray();
                    String name = uri.getLastPathSegment();
                    if (name == null || name.trim().isEmpty()) name = "native-model.zip";
                    pendingNativeFile = bytes;
                    pendingNativeName = name;
                    uploadNative(bytes, name, null);
                } catch (Throwable t) {
                    setNativeError("读取文件失败：" + t);
                }
            }
        }, "modstudio-native-read").start();
    }

    private void uploadNative(byte[] bytes, String name, String choice) {
        try {
            String url = "http://127.0.0.1:" + PORT + "/api/import_raw?name="
                    + URLEncoder.encode(name, "UTF-8");
            if (choice != null && !choice.isEmpty()) {
                url += "&choice=" + URLEncoder.encode(choice, "UTF-8");
            }
            HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
            c.setRequestMethod("POST");
            c.setConnectTimeout(30000);
            c.setReadTimeout(600000);
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/octet-stream");
            c.setFixedLengthStreamingMode(bytes.length);
            OutputStream os = c.getOutputStream();
            os.write(bytes);
            os.flush();
            os.close();
            int code = c.getResponseCode();
            InputStream is = code >= 400 ? c.getErrorStream() : c.getInputStream();
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            if (is != null) {
                byte[] buf = new byte[65536];
                int n;
                while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
                is.close();
            }
            byte[] resp = bos.toByteArray();
            if (resp.length == 0) {
                resp = ("{\"error\":\"后端无响应（HTTP " + code + "）\"}").getBytes(Charset.forName("UTF-8"));
            }
            nativeResult = resp;
            notifyNativeReady();
        } catch (Throwable t) {
            setNativeError("上传到编辑引擎失败：" + t);
        }
    }

    @Override
    protected void onDestroy() {
        if (assetServer != null) {
            assetServer.stop();
            assetServer = null;
        }
        if (serverProcess != null) {
            try {
                serverProcess.destroy();
            } catch (Throwable ignored) {
            }
            serverProcess = null;
        }
        if (web != null) {
            try {
                web.destroy();
            } catch (Throwable ignored) {
            }
        }
        super.onDestroy();
    }

    /** 本地静态服务器：App 启动立即提供 assets/www 里的界面，不等待 Python 后端。 */
    private class AssetServer implements Runnable {
        private final java.net.ServerSocket socket;
        private final int port;
        private Thread thread;

        AssetServer() throws IOException {
            socket = new java.net.ServerSocket(0, 50, java.net.InetAddress.getByName("127.0.0.1"));
            port = socket.getLocalPort();
        }

        int getPort() { return port; }

        void start() {
            thread = new Thread(this, "modstudio-assets");
            thread.setDaemon(true);
            thread.start();
        }

        void stop() {
            try {
                socket.close();
            } catch (Throwable ignored) {
            }
        }

        @Override
        public void run() {
            while (!socket.isClosed()) {
                java.net.Socket client = null;
                try {
                    client = socket.accept();
                    handle(client);
                } catch (Throwable t) {
                    if (!socket.isClosed()) Log.e(TAG, "asset server error", t);
                } finally {
                    if (client != null) {
                        try {
                            client.close();
                        } catch (Throwable ignored) {
                        }
                    }
                }
            }
        }

        private void handle(java.net.Socket client) throws IOException {
            client.setSoTimeout(5000);
            java.io.BufferedReader reader = new java.io.BufferedReader(
                    new java.io.InputStreamReader(client.getInputStream(), "UTF-8"));
            String line = reader.readLine();
            if (line == null) return;
            String[] parts = line.split(" ");
            String path = parts.length >= 2 ? parts[1] : "/";
            int q = path.indexOf('?');
            if (q >= 0) path = path.substring(0, q);
            if (path.isEmpty() || "/".equals(path)) path = "/index.html";

            byte[] data = null;
            String mime = "application/octet-stream";
            if ("/app-config.js".equals(path)) {
                data = "window.__MODSTUDIO_API = 'http://127.0.0.1:8765';".getBytes("UTF-8");
                mime = "application/javascript; charset=utf-8";
            } else if ("/native-import-result".equals(path)) {
                byte[] r = nativeResult;
                if (r == null) r = "{\"error\":\"暂无导入结果\"}".getBytes("UTF-8");
                data = r;
                mime = "application/json; charset=utf-8";
            } else if (!path.contains("..")) {
                mime = mimeOf(path);
                try {
                    java.io.InputStream in = getAssets().open("www" + path);
                    java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream();
                    byte[] buf = new byte[16384];
                    int n;
                    while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
                    in.close();
                    data = bos.toByteArray();
                } catch (IOException e) {
                    data = null;
                }
            }
            java.io.OutputStream out = client.getOutputStream();
            if (data == null) {
                byte[] body = "not found".getBytes("UTF-8");
                String head = "HTTP/1.1 404 Not Found\r\nContent-Type: text/plain\r\nContent-Length: "
                        + body.length + "\r\nConnection: close\r\n\r\n";
                out.write(head.getBytes("US-ASCII"));
                out.write(body);
            } else {
                String head = "HTTP/1.1 200 OK\r\nContent-Type: " + mime
                        + "\r\nContent-Length: " + data.length
                        + "\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n";
                out.write(head.getBytes("US-ASCII"));
                out.write(data);
            }
            out.flush();
        }

        private String mimeOf(String path) {
            String p = path.toLowerCase();
            if (p.endsWith(".html")) return "text/html; charset=utf-8";
            if (p.endsWith(".js") || p.endsWith(".mjs")) return "application/javascript; charset=utf-8";
            if (p.endsWith(".wasm")) return "application/wasm";
            if (p.endsWith(".css")) return "text/css; charset=utf-8";
            if (p.endsWith(".json") || p.endsWith(".webmanifest")) return "application/json; charset=utf-8";
            if (p.endsWith(".png")) return "image/png";
            if (p.endsWith(".jpg") || p.endsWith(".jpeg")) return "image/jpeg";
            if (p.endsWith(".svg")) return "image/svg+xml";
            return "application/octet-stream";
        }
    }

    private class Bridge {
        @JavascriptInterface
        public void pickModelFile() {
            runOnUiThread(new Runnable() {
                public void run() {
                    openNativePicker();
                }
            });
        }

        @JavascriptInterface
        public void nativeImportChoice(final String choice) {
            final byte[] f = pendingNativeFile;
            final String n = pendingNativeName;
            if (f == null || n == null) {
                setNativeError("还没有选择文件");
                return;
            }
            new Thread(new Runnable() {
                public void run() {
                    uploadNative(f, n, choice);
                }
            }, "modstudio-native-choice").start();
        }

        @JavascriptInterface
        public String saveFile(String name, String base64) {
            try {
                byte[] data = Base64.decode(base64, Base64.DEFAULT);
                String path = saveToDownloads(name, data);
                return "OK:" + path;
            } catch (Throwable t) {
                Log.e(TAG, "saveFile failed", t);
                return "ERR:" + String.valueOf(t);
            }
        }

        @JavascriptInterface
        public void toast(String msg) {
            try {
                Toast.makeText(MainActivity.this, msg, Toast.LENGTH_SHORT).show();
            } catch (Throwable ignored) {
            }
        }
    }

    private String saveToDownloads(String name, byte[] data) throws IOException {
        if (Build.VERSION.SDK_INT >= 29) {
            ContentValues v = new ContentValues();
            v.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
            v.put(MediaStore.MediaColumns.MIME_TYPE,
                    name.endsWith(".zip") ? "application/zip" : "application/octet-stream");
            v.put(MediaStore.MediaColumns.RELATIVE_PATH,
                    Environment.DIRECTORY_DOWNLOADS + "/DSH-Go");
            Uri uri = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
            if (uri == null) throw new IOException("MediaStore insert returned null");
            OutputStream os = getContentResolver().openOutputStream(uri);
            if (os == null) throw new IOException("MediaStore openOutputStream returned null");
            try {
                os.write(data);
                os.flush();
            } finally {
                os.close();
            }
            return "Download/DSH-Go/" + name;
        }
        File dir = getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
        if (dir == null) dir = getFilesDir();
        if (!dir.exists()) dir.mkdirs();
        File f = new File(dir, name);
        FileOutputStream fos = new FileOutputStream(f);
        try {
            fos.write(data);
        } finally {
            fos.close();
        }
        return f.getAbsolutePath();
    }
}
