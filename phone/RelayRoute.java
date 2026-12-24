package top.xinmatrix.secretarylab;

import java.io.IOException;

/** An authenticated QR can override a private build's default. Never downgrade on failure. */
final class RelayRoute {
    private RelayRoute() {}

    private static String checked(String endpoint) throws IOException {
        if(endpoint==null || endpoint.length()>259 ||
            !endpoint.matches("(?:[A-Za-z0-9-]+\\.)*[A-Za-z0-9-]+:[1-9][0-9]{0,4}"))
            throw new IOException("Invalid relay");
        int colon=endpoint.lastIndexOf(':');
        if(colon>253 || Integer.parseInt(endpoint.substring(colon+1))>65535)
            throw new IOException("Invalid relay");
        return endpoint;
    }

    static String choose(String bundled,String saved) throws IOException {
        if(saved!=null && !saved.isEmpty()) return checked(saved);
        return bundled==null?"":checked(bundled);
    }

    static String invitation(String bundled,String endpoint) throws IOException {
        if(!"home".equals(endpoint)) return checked(endpoint);
        if(bundled!=null) throw new IOException("Relay required");
        return "";
    }
}
