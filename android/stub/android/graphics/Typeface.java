package android.graphics;
public class Typeface {
    public static final int BOLD = 1, NORMAL = 0;
    public static final Typeface DEFAULT = new Typeface();
    public static final Typeface MONOSPACE = new Typeface();
    public static Typeface create(String family, int style){ return new Typeface(); }
}
