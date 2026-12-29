package android.content;
import android.net.Uri; import java.io.InputStream; import java.io.OutputStream; import java.io.FileNotFoundException;
public class ContentResolver {
    public android.database.Cursor query(android.net.Uri u, String[] proj, String sel,
            String[] args, String sort){ return null; }
    public InputStream openInputStream(Uri u) throws FileNotFoundException { return null; }
    public OutputStream openOutputStream(Uri u) throws FileNotFoundException { return null; }
    public Uri insert(Uri u, ContentValues values){ return null; }
}
