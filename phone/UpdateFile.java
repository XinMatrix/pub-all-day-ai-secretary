package top.xinmatrix.secretarylab;

import android.content.*;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import java.io.*;

/** One verified APK in private cache. Only its exact URI receives a temporary read grant. */
public final class UpdateFile extends ContentProvider {
    static final String MIME="application/vnd.android.package-archive";

    static File cached(Context c,String digest) {
        if(digest==null || !digest.matches("[0-9a-f]{64}")) throw new IllegalArgumentException();
        return new File(c.getCacheDir(),"update-"+digest+".apk");
    }

    static Uri uri(Context c,File apk) {
        return new Uri.Builder().scheme("content").authority(c.getPackageName()+".updates")
            .appendPath(apk.getName()).build();
    }

    private File resolve(Uri uri) {
        String name=uri.getLastPathSegment();
        if(name==null || !name.matches("update-[0-9a-f]{64}\\.apk")) throw new SecurityException();
        File file=cached(getContext(),name.substring(7,71));
        if(!uri(getContext(),file).equals(uri) || !file.isFile()) throw new SecurityException();
        return file;
    }

    @Override public boolean onCreate() {return true;}
    @Override public String getType(Uri uri) {resolve(uri);return MIME;}
    @Override public ParcelFileDescriptor openFile(Uri uri,String mode) throws FileNotFoundException {
        if(!"r".equals(mode)) throw new SecurityException();
        return ParcelFileDescriptor.open(resolve(uri),ParcelFileDescriptor.MODE_READ_ONLY);
    }
    @Override public Cursor query(Uri uri,String[] projection,String selection,String[] args,String sort) {
        File file=resolve(uri);
        String[] cols=projection==null?new String[]{OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE}:projection;
        MatrixCursor result=new MatrixCursor(cols,1);
        MatrixCursor.RowBuilder row=result.newRow();
        for(String col:cols) {
            if(OpenableColumns.DISPLAY_NAME.equals(col)) row.add("Secretary.apk");
            else if(OpenableColumns.SIZE.equals(col)) row.add(file.length());
            else row.add(null);
        }
        return result;
    }
    @Override public Uri insert(Uri u,ContentValues v) {throw new UnsupportedOperationException();}
    @Override public int delete(Uri u,String s,String[] a) {throw new UnsupportedOperationException();}
    @Override public int update(Uri u,ContentValues v,String s,String[] a) {throw new UnsupportedOperationException();}
}
