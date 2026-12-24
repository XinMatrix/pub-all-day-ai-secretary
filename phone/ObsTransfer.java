package top.xinmatrix.secretarylab;

import java.io.*;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.util.*;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/** One foreground transfer. Keep resumable, immutable ciphertext, never IAM secrets. */
final class ObsTransfer implements Closeable {
    static final int PART=2*1024*1024, COUNT=16;
    private final byte[] key;
    private final String prefix;
    private final URL fetch;
    final String bucket;
    private final Map<Integer,File> blocks=new LinkedHashMap<>();
    private final Set<Integer> accepted=new HashSet<>();
    private URL[] destinations;
    private long deadline;
    private byte[] commit;

    interface Transport {
        byte[] get(URL address) throws Exception;
        void put(URL address,byte[] body) throws Exception;
        void report(String progress);
    }

    ObsTransfer(String code) throws Exception {
        String[] fields=code.split(" ",-1);
        if(fields.length!=4 || !fields[0].equals("obs80") || !fields[1].matches("[0-9a-f]{24}"))
            throw new IOException("Invalid invitation");
        key=Base64.getUrlDecoder().decode(fields[2]);
        if(key.length!=32) throw new IOException("Invalid key");
        prefix=fields[1]+"/";
        fetch=check(fields[3],"grant");
        bucket=fetch.getHost().split("\\.")[0];
    }

    private URL check(String raw,String label) throws Exception {
        URL url=new URL(raw);
        if(!url.getProtocol().equals("https") || url.getPort()!=-1 || url.getUserInfo()!=null
            || url.getRef()!=null || url.getQuery()==null
            || !url.getHost().matches("[a-z0-9-]{3,63}\\.obs\\.[a-z0-9-]+\\.myhuaweicloud\\.com")
            || !url.getPath().equals("/secretary80/v1/"+prefix+label)
            || (fetch!=null && !fetch.getHost().equals(url.getHost())))
            throw new IOException("Unexpected storage endpoint");
        return url;
    }

    private byte[] crypt(int mode,String label,byte[] input,int length) throws Exception {
        boolean seal=mode==Cipher.ENCRYPT_MODE;
        if(!seal && length<28) throw new IOException("Short ciphertext");
        byte[] nonce=new byte[12];
        if(seal) new SecureRandom().nextBytes(nonce);
        else System.arraycopy(input,0,nonce,0,12);
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(mode,new SecretKeySpec(key,"AES"),new GCMParameterSpec(128,nonce));
        cipher.updateAAD(("Secretary80-v1"+prefix+label).getBytes(StandardCharsets.UTF_8));
        if(!seal) return cipher.doFinal(input,12,length-12);
        byte[] out=Arrays.copyOf(nonce,12+cipher.getOutputSize(length));
        cipher.doFinal(input,0,length,out,12);
        return out;
    }

    private String stage(File cache,int slot,InputStream input) throws Exception {
        MessageDigest digest=MessageDigest.getInstance("SHA-256");
        byte[] data=new byte[PART];
        int total=0;
        String ext=null;
        try(InputStream stream=new BufferedInputStream(input)) {
            for(int i=0;;i++) {
                int used=0,n;
                while(used<PART && (n=stream.read(data,used,PART-used))>0) used+=n;
                if(used==0) break;
                if(i>=COUNT) throw new IOException("Too large");
                if(i==0) {
                    if(slot==0 && used>=8 && data[0]==(byte)0x89 && data[1]=='P' && data[2]=='N' && data[3]=='G')
                        ext="png";
                    else if(slot==0 && used>=3 && data[0]==(byte)0xff && data[1]==(byte)0xd8 && data[2]==(byte)0xff)
                        ext="jpg";
                    else if(slot==1 && used>=12 && new String(data,4,4,StandardCharsets.US_ASCII).equals("ftyp"))
                        ext="mp4";
                    else throw new IOException("Unsupported format");
                }
                digest.update(data,0,used);
                total+=used;
                File file=File.createTempFile("obs80-",".part",cache);
                blocks.put(slot*COUNT+i,file);
                try(OutputStream writer=new FileOutputStream(file)) {
                    writer.write(crypt(Cipher.ENCRYPT_MODE,slot+"-"+i,data,used));
                }
            }
        }
        if(total==0) throw new IOException("Empty file");
        StringBuilder hash=new StringBuilder();
        for(byte b:digest.digest()) hash.append(String.format(Locale.ROOT,"%02x",b&255));
        return ext+" "+total+" "+hash;
    }

    void prepare(File cache,InputStream photo,InputStream video) throws Exception {
        if(commit!=null || !blocks.isEmpty()) throw new IOException("Already staged");
        String manifest=stage(cache,0,photo)+"\n"+stage(cache,1,video);
        byte[] data=manifest.getBytes(StandardCharsets.US_ASCII);
        commit=crypt(Cipher.ENCRYPT_MODE,"ready",data,data.length);
    }

    static final class Expired extends IOException {}

    void send(Transport link) throws Exception {
        if(commit==null) throw new IOException("Missing samples");
        if(destinations==null) {
            byte[] blob=link.get(fetch);
            String[] lines=new String(crypt(Cipher.DECRYPT_MODE,"grant",blob,blob.length),
                StandardCharsets.UTF_8).split("\n",-1);
            if(lines.length!=2*COUNT+2) throw new IOException("Invalid grant");
            deadline=Long.parseLong(lines[0]);
            URL[] checked=new URL[2*COUNT+1];
            for(int i=0;i<checked.length;i++) checked[i]=check(lines[i+1],i==2*COUNT?"ready":i/COUNT+"-"+i%COUNT);
            destinations=checked;
        }
        for(Map.Entry<Integer,File> entry:blocks.entrySet()) {
            if(deadline<=System.currentTimeMillis()/1000) throw new Expired();
            int i=entry.getKey();
            if(accepted.contains(i)) continue;
            link.report("正在上传  "+(accepted.size()+1)+" / "+blocks.size());
            File file=entry.getValue();
            if(file.length()>PART+28 || file.length()<=28) throw new IOException("Invalid cache");
            byte[] blob=new byte[(int)file.length()];
            try(DataInputStream in=new DataInputStream(new FileInputStream(file))) {in.readFully(blob);}
            link.put(destinations[i],blob);
            accepted.add(i);
        }
        link.report("正在通知电脑");
        link.put(destinations[2*COUNT],commit);
    }

    @Override public void close() {
        for(File file:blocks.values()) file.delete();
        blocks.clear();
        Arrays.fill(key,(byte)0);
        commit=null;
        destinations=null;
    }
}
