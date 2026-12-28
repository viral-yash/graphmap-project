package com.ecip.controlplane.config;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.crypto.Mac;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.PBEKeySpec;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.Base64;
import java.util.HexFormat;

@Component
public class SecurityUtil {
    private static final int ITERATIONS = 120_000;
    private static final int KEY_LENGTH = 256;
    private static final SecureRandom RANDOM = new SecureRandom();

    private final byte[] secretBytes;
    private final long ttlSeconds;

    public SecurityUtil(
            @Value("${ecip.token-secret}") String secret,
            @Value("${ecip.token-ttl-seconds}") long ttlSeconds
    ) {
        this.secretBytes = secret.getBytes(StandardCharsets.UTF_8);
        this.ttlSeconds = ttlSeconds;
    }

    public String hashPassword(String password) {
        byte[] salt = new byte[16];
        RANDOM.nextBytes(salt);
        String saltHex = HexFormat.of().formatHex(salt);
        return "pbkdf2_sha256$" + saltHex + "$" + derive(password, saltHex);
    }

    public boolean verifyPassword(String password, String storedHash) {
        if (storedHash == null) return false;
        String[] parts = storedHash.split("\\$", 3);
        if (parts.length != 3 || !"pbkdf2_sha256".equals(parts[0])) return false;
        String actual = derive(password, parts[1]);
        return MessageDigest.isEqual(
                actual.getBytes(StandardCharsets.UTF_8),
                parts[2].getBytes(StandardCharsets.UTF_8)
        );
    }

    private String derive(String password, String saltHex) {
        try {
            PBEKeySpec spec = new PBEKeySpec(
                    password.toCharArray(),
                    saltHex.getBytes(StandardCharsets.UTF_8),
                    ITERATIONS,
                    KEY_LENGTH
            );
            SecretKeyFactory skf = SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256");
            return HexFormat.of().formatHex(skf.generateSecret(spec).getEncoded());
        } catch (Exception e) {
            throw new IllegalStateException("Password hashing failed", e);
        }
    }

    public String createToken(String userId, String tenantId, String role) {
        long now = Instant.now().getEpochSecond();
        long exp = now + ttlSeconds;
        String payload = userId + "|" + tenantId + "|" + role + "|" + now + "|" + exp;
        String body = Base64.getUrlEncoder().withoutPadding()
                .encodeToString(payload.getBytes(StandardCharsets.UTF_8));
        String sig = sign(body);
        return body + "." + sig;
    }

    public TokenClaims verifyToken(String token) {
        if (token == null || !token.contains(".")) return null;
        String[] parts = token.split("\\.", 2);
        String expected = sign(parts[0]);
        if (!MessageDigest.isEqual(
                expected.getBytes(StandardCharsets.UTF_8),
                parts[1].getBytes(StandardCharsets.UTF_8))) {
            return null;
        }
        try {
            String decoded = new String(Base64.getUrlDecoder().decode(parts[0]), StandardCharsets.UTF_8);
            String[] fields = decoded.split("\\|");
            if (fields.length != 5) return null;
            long exp = Long.parseLong(fields[4]);
            if (exp < Instant.now().getEpochSecond()) return null;
            return new TokenClaims(fields[0], fields[1], fields[2]);
        } catch (Exception e) {
            return null;
        }
    }

    private String sign(String body) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secretBytes, "HmacSHA256"));
            return Base64.getUrlEncoder().withoutPadding()
                    .encodeToString(mac.doFinal(body.getBytes(StandardCharsets.US_ASCII)));
        } catch (Exception e) {
            throw new IllegalStateException("Token signing failed", e);
        }
    }

    public record TokenClaims(String userId, String tenantId, String role) {}
}
