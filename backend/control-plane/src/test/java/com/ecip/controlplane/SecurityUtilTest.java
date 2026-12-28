package com.ecip.controlplane;

import com.ecip.controlplane.config.SecurityUtil;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class SecurityUtilTest {

    @Test
    void passwordHashingAndVerification() {
        SecurityUtil util = new SecurityUtil("unit-test-secret", 60);
        String hashed = util.hashPassword("MyPass123!");
        assertTrue(hashed.startsWith("pbkdf2_sha256$"));
        assertTrue(util.verifyPassword("MyPass123!", hashed));
        assertFalse(util.verifyPassword("WrongPass", hashed));
        assertFalse(util.verifyPassword("x", null));
        assertFalse(util.verifyPassword("x", "invalid"));
    }

    @Test
    void tokenRoundtripTamperAndExpiry() {
        SecurityUtil util = new SecurityUtil("unit-test-secret", 60);
        String token = util.createToken("usr_1", "org_1", "Owner");
        SecurityUtil.TokenClaims claims = util.verifyToken(token);
        assertNotNull(claims);
        assertEquals("usr_1", claims.userId());
        assertEquals("org_1", claims.tenantId());
        assertEquals("Owner", claims.role());

        assertNull(util.verifyToken(null));
        assertNull(util.verifyToken("not-a-token"));
        assertNull(util.verifyToken(token + "tamper"));

        SecurityUtil expiredUtil = new SecurityUtil("unit-test-secret", -5);
        String expired = expiredUtil.createToken("usr_1", "org_1", "Owner");
        assertNull(expiredUtil.verifyToken(expired));
    }
}
