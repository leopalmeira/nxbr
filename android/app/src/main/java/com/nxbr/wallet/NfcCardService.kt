package com.nxbr.wallet
import android.nfc.cardemulation.HostApduService
import android.os.Bundle

class NfcCardService : HostApduService() {
    override fun processCommandApdu(commandApdu: ByteArray, extras: Bundle?): ByteArray {
        if (commandApdu.size < 4) return SW_WRONG_LENGTH
        if ((commandApdu[1].toInt() and 0xFF) == INS_SELECT) {
            val aid = byteArrayOf(0xF0.toByte(), 0x4E, 0x58, 0x42, 0x52, 0x01)
            val lc = commandApdu.getOrNull(4)?.toInt()?.and(0xFF) ?: return SW_WRONG_LENGTH
            if (commandApdu.size < 5 + lc) return SW_WRONG_LENGTH
            return if (commandApdu.copyOfRange(5, 5 + lc).contentEquals(aid)) SW_OK else SW_NOT_FOUND
        }
        if ((commandApdu[1].toInt() and 0xFF) == INS_GET_DATA) {
            val data = payload ?: return SW_CONDITIONS_NOT_SATISFIED
            val offset = ((commandApdu[2].toInt() and 0xFF) shl 8) or (commandApdu[3].toInt() and 0xFF)
            if (offset > data.size) return SW_WRONG_LENGTH
            return data.copyOfRange(offset, minOf(offset + MAX_CHUNK, data.size)) + SW_OK
        }
        return SW_INS_NOT_SUPPORTED
    }
    override fun onDeactivated(reason: Int) = Unit
    companion object {
        private const val INS_SELECT = 0xA4
        private const val INS_GET_DATA = 0xCA
        private const val MAX_CHUNK = 220
        private val SW_OK = byteArrayOf(0x90.toByte(), 0x00)
        private val SW_NOT_FOUND = byteArrayOf(0x6A, 0x82.toByte())
        private val SW_WRONG_LENGTH = byteArrayOf(0x67, 0x00)
        private val SW_CONDITIONS_NOT_SATISFIED = byteArrayOf(0x69, 0x85.toByte())
        private val SW_INS_NOT_SUPPORTED = byteArrayOf(0x6D, 0x00)
        @Volatile private var payload: ByteArray? = null
        fun setPayload(kind: String, json: String) {
            require(kind == "CHARGE" || kind == "PAYMENT")
            val bytes = json.toByteArray(Charsets.UTF_8)
            require(bytes.size <= 48 * 1024)
            payload = bytes
        }
    }
}
