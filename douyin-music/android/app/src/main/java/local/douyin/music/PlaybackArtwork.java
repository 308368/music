package local.douyin.music;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;

import com.chaquo.python.PyObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Loads bounded album artwork through the player's existing cover routes. */
final class PlaybackArtwork {
    private static final String NEKO_COVER = "https://music.nekocore.cn/api/music/cover/";
    private static final String PROVIDER_COVER = "/api/cover?";
    private static final Pattern NEKO_ID = Pattern.compile("neko-([1-9][0-9]{0,14})");
    private static final int MAX_BYTES = 1024 * 1024;
    private static final int MAX_SOURCE_SIDE = 8192;
    private static final int MAX_ARTWORK_SIDE = 384;

    private PlaybackArtwork() {}

    static Bitmap load(Context context, String trackId, String thumbnail) {
        String route = coverRoute(trackId, thumbnail);
        if (route == null || Thread.currentThread().isInterrupted()) return null;
        try {
            byte[] data = route.startsWith(PROVIDER_COVER)
                    ? providerCover(context, route.substring(PROVIDER_COVER.length()))
                    : nekoCover(context, route);
            return data == null || Thread.currentThread().isInterrupted() ? null : decode(data);
        } catch (IOException | RuntimeException unavailable) {
            return null;
        }
    }

    static String coverRoute(String trackId, String thumbnail) {
        if (!PlaybackQueue.isValidTrackId(trackId)) return null;
        Matcher neko = NEKO_ID.matcher(trackId);
        if (neko.matches()) return NEKO_COVER + neko.group(1);
        String provider = PROVIDER_COVER + "id=" + trackId;
        return (trackId.startsWith("gd-") || trackId.startsWith("jamendo-")) && provider.equals(thumbnail)
                ? provider : null;
    }

    private static byte[] providerCover(Context context, String query) {
        List<PyObject> result = PhoneMusic.cover(context, query);
        return result.get(0).toString().startsWith("image/") ? result.get(1).toJava(byte[].class) : null;
    }

    private static byte[] nekoCover(Context context, String url) throws IOException {
        HttpURLConnection connection = PhoneMusic.openNekoCover(context, url);
        try {
            if (connection.getResponseCode() != HttpURLConnection.HTTP_OK) return null;
            String mime = connection.getContentType();
            if (mime == null || !mime.startsWith("image/") || connection.getContentLength() > MAX_BYTES) return null;
            try (InputStream input = connection.getInputStream(); ByteArrayOutputStream bytes = new ByteArrayOutputStream()) {
                byte[] chunk = new byte[8192];
                for (int read; (read = input.read(chunk)) >= 0; ) {
                    if (bytes.size() + read > MAX_BYTES || Thread.currentThread().isInterrupted()) return null;
                    bytes.write(chunk, 0, read);
                }
                return bytes.toByteArray();
            }
        } finally {
            connection.disconnect();
        }
    }

    private static Bitmap decode(byte[] data) {
        if (data.length == 0 || data.length > MAX_BYTES) return null;
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(data, 0, data.length, options);
        int largestSide = Math.max(options.outWidth, options.outHeight);
        if (options.outWidth <= 0 || options.outHeight <= 0 || largestSide > MAX_SOURCE_SIDE) return null;

        options.inJustDecodeBounds = false;
        options.inSampleSize = 1;
        while (largestSide / options.inSampleSize > MAX_ARTWORK_SIDE * 2) options.inSampleSize *= 2;
        Bitmap bitmap = BitmapFactory.decodeByteArray(data, 0, data.length, options);
        if (bitmap == null) return null;
        largestSide = Math.max(bitmap.getWidth(), bitmap.getHeight());
        if (largestSide <= MAX_ARTWORK_SIDE) return bitmap;
        float scale = (float) MAX_ARTWORK_SIDE / largestSide;
        Bitmap scaled = Bitmap.createScaledBitmap(bitmap, Math.max(1, Math.round(bitmap.getWidth() * scale)),
                Math.max(1, Math.round(bitmap.getHeight() * scale)), true);
        if (scaled != bitmap) bitmap.recycle();
        return scaled;
    }
}
