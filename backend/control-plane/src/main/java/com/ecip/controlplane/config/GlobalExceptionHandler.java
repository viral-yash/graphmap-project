package com.ecip.controlplane.config;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.stream.Collectors;

@RestControllerAdvice
public class GlobalExceptionHandler {
    private static final Logger log = LoggerFactory.getLogger(GlobalExceptionHandler.class);

    private ResponseEntity<Map<String, Object>> envelope(
            String code, String message, HttpStatus status, boolean retryable) {
        String cid = MDC.get(CorrelationIdFilter.MDC_KEY);
        Map<String, Object> err = new LinkedHashMap<>();
        err.put("code", code);
        err.put("message", message);
        err.put("correlation_id", cid != null ? cid : "-");
        err.put("retryable", retryable);
        return ResponseEntity.status(status)
                .header(CorrelationIdFilter.HEADER, cid != null ? cid : "-")
                .body(Map.of("error", err));
    }

    @ExceptionHandler(ApiException.class)
    public ResponseEntity<Map<String, Object>> handleApiException(ApiException ex) {
        log.warn("domain_error code={} status={}", ex.getCode(), ex.getStatus().value());
        return envelope(ex.getCode(), ex.getMessage(), ex.getStatus(), ex.isRetryable());
    }

    @ExceptionHandler(MethodArgumentNotValidException.class)
    public ResponseEntity<Map<String, Object>> handleValidation(MethodArgumentNotValidException ex) {
        String fields = ex.getBindingResult().getFieldErrors().stream()
                .map(fe -> fe.getField() + ": " + fe.getDefaultMessage())
                .collect(Collectors.joining(", "));
        log.warn("validation_failed fields={}", fields);
        return envelope("VALIDATION_ERROR", "Invalid request (" + fields + ").", HttpStatus.BAD_REQUEST, false);
    }

    @ExceptionHandler(Exception.class)
    public ResponseEntity<Map<String, Object>> handleUnexpected(Exception ex) {
        log.error("unhandled_exception type={}", ex.getClass().getSimpleName(), ex);
        return envelope(
                "INTERNAL_ERROR",
                "An unexpected internal error occurred. Use correlation_id when contacting support.",
                HttpStatus.INTERNAL_SERVER_ERROR,
                false
        );
    }
}
