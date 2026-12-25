export function QrCode({ value, size = 280, alt = 'Payment QR code', onError }: { value: string; size?: number; alt?: string; onError?: () => void }) {
  return (
    <img
      alt={alt}
      onError={onError}
      className="qr"
      width={size}
      height={size}
      src={`/api/qr.svg?data=${encodeURIComponent(value)}`}
    />
  )
}
