package top.xinmatrix.secretarylab;

import java.io.*;
import java.net.*;
import java.security.KeyStore;
import java.security.cert.CertificateFactory;
import javax.net.ssl.*;

final class Peer {
    private static final String ALIAS="secretary.phone.v1";

    private static synchronized KeyStore.PrivateKeyEntry identity() throws Exception {
        KeyStore store=KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (!store.containsAlias(ALIAS)) {
            java.security.KeyPairGenerator gen=java.security.KeyPairGenerator.getInstance("EC","AndroidKeyStore");
            gen.initialize(new android.security.keystore.KeyGenParameterSpec.Builder(ALIAS,
                android.security.keystore.KeyProperties.PURPOSE_SIGN)
                .setAlgorithmParameterSpec(new java.security.spec.ECGenParameterSpec("secp256r1"))
                .setDigests(android.security.keystore.KeyProperties.DIGEST_SHA256).build());
            gen.generateKeyPair();
        }
        return (KeyStore.PrivateKeyEntry)store.getEntry(ALIAS,null);
    }

    static String authenticate(BufferedReader reader,OutputStream out,String mode) throws Exception {
        java.nio.charset.Charset ascii=java.nio.charset.StandardCharsets.US_ASCII;
        out.write(("device/1 "+mode+"\n").getBytes(ascii));
        out.flush();
        String challenge=reader.readLine();
        if (challenge==null || !challenge.matches("secretary-device-v1 "+
                java.util.regex.Pattern.quote(mode)+" [a-f0-9]{64}"))
            return "WAIT".equals(challenge) ? "WAIT" : "FAIL";
        KeyStore.PrivateKeyEntry entry=identity();
        java.security.Signature signature=java.security.Signature.getInstance("SHA256withECDSA");
        signature.initSign(entry.getPrivateKey());
        signature.update(challenge.getBytes(ascii));
        java.util.Base64.Encoder b64=java.util.Base64.getEncoder();
        out.write((b64.encodeToString(entry.getCertificate().getPublicKey().getEncoded())+" "+
            b64.encodeToString(signature.sign())+"\n").getBytes(ascii));
        out.flush();
        return reader.readLine();
    }

    static SSLSocket connect(android.content.Context context, java.util.function.Consumer<Socket> track) throws Exception {
        return dial(context,track,route(context));
    }

    private static String bundled(android.content.Context c) throws IOException {
        try (InputStream in=c.getAssets().open("default-relay");
             InputStreamReader r=new InputStreamReader(in,java.nio.charset.StandardCharsets.US_ASCII)) {
            StringBuilder s=new StringBuilder();
            int ch;
            while((ch=r.read())!=-1) {
                if(s.length()>=512) throw new IOException("Invalid route");
                s.append((char)ch);
            }
            return s.toString().trim();
        } catch(FileNotFoundException absent) {
            return null; // Only builds without a relay asset may default to LAN.
        }
    }

    static String route(android.content.Context c) throws IOException {
        return RelayRoute.choose(bundled(c),c.getSharedPreferences("network",0).getString("relay",""));
    }

    static void restoreDefault(android.content.Context c) {
        c.getSharedPreferences("network",0).edit().remove("relay").apply();
    }

    static boolean enroll(android.content.Context c,String invite) throws Exception {
        if(invite.startsWith("http://")) {
            java.net.URI qr=new java.net.URI(invite);
            String host;
            try(BufferedReader r=new BufferedReader(new InputStreamReader(c.getAssets().open("host")))) {
                host=r.readLine();
            }
            String fragment=qr.getRawFragment();
            if(!host.equals(qr.getHost()) || qr.getPort()!=18444 || qr.getRawUserInfo()!=null ||
                qr.getRawQuery()!=null || !qr.getRawPath().matches("/[a-zA-Z0-9_-]{22}/Secretary\\.apk")
                || fragment==null || !fragment.matches("s80/(home|[a-zA-Z0-9.-]{1,253}:[0-9]{1,5})/[a-f0-9]{48}"))
                return false;
            String[] parts=fragment.split("/");
            invite="secretary80 "+parts[1]+" join/1/"+parts[2];
        }
        String[] args=invite.split(" ",-1);
        if (args.length!=3 || !"secretary80".equals(args[0])
                || !args[1].matches("home|[a-zA-Z0-9.-]{1,253}:[0-9]{1,5}") || !args[2].matches("join/1/[a-f0-9]{48}"))
            return false;
        String relay=RelayRoute.invitation(bundled(c),args[1]);
        try (SSLSocket socket=dial(c,unused->{},relay)) {
            BufferedReader in=new BufferedReader(new InputStreamReader(socket.getInputStream(),
                java.nio.charset.StandardCharsets.UTF_8));
            if (!"LINKED".equals(authenticate(in,socket.getOutputStream(),args[2]))) return false;
            return c.getSharedPreferences("network",0).edit().putString("relay",relay).commit();
        }
    }

    static SSLSocket dial(android.content.Context context,java.util.function.Consumer<Socket> track,
                                    String relay) throws Exception {
        String host;
        try(BufferedReader br=new BufferedReader(new InputStreamReader(context.getAssets().open("host")))){
            host=br.readLine();
        }
        KeyStore trust=KeyStore.getInstance(KeyStore.getDefaultType());
        trust.load(null,null);
        try(InputStream in=context.getAssets().open("peer.der")) {
            trust.setCertificateEntry("pc",CertificateFactory.getInstance("X.509").generateCertificate(in));
        }
        TrustManagerFactory tm=TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        tm.init(trust);
        SSLContext tls=SSLContext.getInstance("TLS");
        tls.init(null,tm.getTrustManagers(),null);
        Socket raw=new Socket();
        try {
            track.accept(raw);
            String[] route=relay.isEmpty()?new String[]{host,"18443"}:relay.split(":");
            int port=Integer.parseInt(route[1]);
            raw.connect(new InetSocketAddress(route[0],port),5500);
            // The TLS peer is the pinned PC; the relay only forwards bytes.
            SSLSocket s=(SSLSocket)tls.getSocketFactory().createSocket(raw,host,port,true);
            track.accept(s);
            SSLParameters params=s.getSSLParameters();
            params.setEndpointIdentificationAlgorithm("HTTPS");
            s.setSSLParameters(params);
            s.setSoTimeout(9000);
            s.setTcpNoDelay(true);
            s.startHandshake();
            java.security.cert.X509Certificate cert = (java.security.cert.X509Certificate)trust.getCertificate("pc");
            cert.checkValidity();
            if (!cert.equals(s.getSession().getPeerCertificates()[0])) throw new SSLException("Peer changed");
            return s;
        } catch (Exception ex) {
            raw.close();
            throw ex;
        }
    }
}
