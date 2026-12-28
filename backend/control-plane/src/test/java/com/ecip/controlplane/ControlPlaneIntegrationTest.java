package com.ecip.controlplane;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;

import static org.hamcrest.Matchers.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest
@AutoConfigureMockMvc
class ControlPlaneIntegrationTest {

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper mapper;

    private String loginAsDemo() throws Exception {
        MvcResult res = mockMvc.perform(post("/api/v1/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"email\":\"admin@ecip.local\",\"password\":\"ecip1234\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.access_token").isNotEmpty())
                .andReturn();
        JsonNode json = mapper.readTree(res.getResponse().getContentAsString());
        return "Bearer " + json.get("access_token").asText();
    }

    @Test
    void healthReadyAndCorrelationId() throws Exception {
        mockMvc.perform(get("/health").header("X-Correlation-ID", "java-trace-1"))
                .andExpect(status().isOk())
                .andExpect(header().string("X-Correlation-ID", "java-trace-1"))
                .andExpect(jsonPath("$.runtime").value("java-21-spring-boot"));

        mockMvc.perform(get("/ready"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.ready").value(true));
    }

    @Test
    void errorEnvelopeOnAuthAndValidationFailures() throws Exception {
        mockMvc.perform(get("/api/v1/projects"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.error.code").value("UNAUTHENTICATED"))
                .andExpect(jsonPath("$.error.correlation_id").isNotEmpty());

        mockMvc.perform(get("/api/v1/projects").header("Authorization", "Bearer invalid"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.error.code").value("INVALID_TOKEN"));

        mockMvc.perform(post("/api/v1/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"email\":\"admin@ecip.local\",\"password\":\"wrong\"}"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.error.code").value("INVALID_CREDENTIALS"));

        mockMvc.perform(post("/api/v1/auth/login")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"email\":\"not-an-email\"}"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("VALIDATION_ERROR"));
    }

    @Test
    void fullControlPlaneWorkflowAndCrossTenantIsolation() throws Exception {
        String demoAuth = loginAsDemo();

        mockMvc.perform(get("/api/v1/auth/me").header("Authorization", demoAuth))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.email").value("admin@ecip.local"));

        // Workspaces CRUD
        mockMvc.perform(get("/api/v1/workspaces").header("Authorization", demoAuth))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items", hasSize(greaterThanOrEqualTo(1))));

        MvcResult wsRes = mockMvc.perform(post("/api/v1/workspaces")
                        .header("Authorization", demoAuth)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"name\":\"QA Java Workspace\",\"description\":\"Test ws\"}"))
                .andExpect(status().isCreated())
                .andReturn();
        String wsId = mapper.readTree(wsRes.getResponse().getContentAsString()).get("id").asText();

        // Missing workspace returns 404
        mockMvc.perform(post("/api/v1/projects")
                        .header("Authorization", demoAuth)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"workspace_id\":\"missing\",\"name\":\"Nope\"}"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.error.code").value("NOT_FOUND"));

        // Project & Connection CRUD
        MvcResult projRes = mockMvc.perform(post("/api/v1/projects")
                        .header("Authorization", demoAuth)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"workspace_id\":\"" + wsId + "\",\"name\":\"Java Service\",\"description\":\"Demo\"}"))
                .andExpect(status().isCreated())
                .andReturn();
        String projId = mapper.readTree(projRes.getResponse().getContentAsString()).get("id").asText();

        mockMvc.perform(get("/api/v1/projects").header("Authorization", demoAuth))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items", hasSize(greaterThanOrEqualTo(2))));

        mockMvc.perform(post("/api/v1/projects/" + projId + "/connections")
                        .header("Authorization", demoAuth)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"provider\":\"github\",\"name\":\"GH Conn\"}"))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.secretRef").value(startsWith("local-vault://github/")));

        mockMvc.perform(get("/api/v1/projects/" + projId + "/connections")
                        .header("Authorization", demoAuth))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items", hasSize(1)));

        mockMvc.perform(get("/api/v1/audit-events").header("Authorization", demoAuth))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.items", hasSize(greaterThanOrEqualTo(3))));

        // Register second org & verify duplicate email 409 + cross-tenant 403
        MvcResult reg2 = mockMvc.perform(post("/api/v1/auth/register")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"email\":\"other@java.local\",\"password\":\"secret123\",\"display_name\":\"Other\",\"organization_name\":\"Other Corp\"}"))
                .andExpect(status().isCreated())
                .andReturn();
        String otherAuth = "Bearer " + mapper.readTree(reg2.getResponse().getContentAsString()).get("access_token").asText();

        mockMvc.perform(post("/api/v1/auth/register")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"email\":\"other@java.local\",\"password\":\"secret123\",\"display_name\":\"Dup\",\"organization_name\":\"Dup Corp\"}"))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.error.code").value("EMAIL_EXISTS"));

        mockMvc.perform(get("/api/v1/projects/" + projId + "/connections")
                        .header("Authorization", otherAuth))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.error.code").value("ACCESS_DENIED"));
    }
}
