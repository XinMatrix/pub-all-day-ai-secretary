package top.xinmatrix.secretarylab;

import java.io.*;
import java.net.*;
import java.security.KeyStore;
import java.security.cert.CertificateFactory;
import javax.net.ssl.*;

final class Peer {
    static String host(android.content.Context context) {
        try (BufferedReader br = new BufferedReader(new InputStreamReader(context.getAssets().open("host")))) {
            return br.readLine();
        } catch (IOException e) { return "地址不可用"; }
    }
    static SSLSocket connect(android.content.Context context, java.util.function.Consumer<Socket> track) throws Exception {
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
            raw.connect(new InetSocketAddress(host,18443),5500);
            SSLSocket s=(SSLSocket)tls.getSocketFactory().createSocket(raw,host,18443,true);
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
