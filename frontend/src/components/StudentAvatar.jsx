import { useEffect, useState } from 'react';

const AVATARS = [
  '/assets/student-avatars/student-01.webp',
  '/assets/student-avatars/student-02.webp',
  '/assets/student-avatars/student-03.webp',
  '/assets/student-avatars/student-04.webp',
  '/assets/student-avatars/student-05.webp',
  '/assets/student-avatars/student-06.webp',
  '/assets/student-avatars/student-07.webp',
  '/assets/student-avatars/student-08.webp',
];

function stableAvatarIndex(id) {
  let hash = 2166136261;
  for (let index = 0; index < id.length; index += 1) {
    hash ^= id.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0) % AVATARS.length;
}

function initialsFor(name, email) {
  const label = (name || email || '').trim();
  if (!label) return '?';
  const parts = label.split(/[\s@._+-]+/).filter(Boolean);
  if (parts.length > 1) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  return parts[0].slice(0, 2).toUpperCase();
}

export default function StudentAvatar({
  userId,
  name = '',
  email = '',
  size = 40,
  className = '',
}) {
  const id = typeof userId === 'string' && userId.trim() ? userId.trim() : '';
  const avatarSrc = id ? AVATARS[stableAvatarIndex(id)] : '';
  const [imageFailed, setImageFailed] = useState(false);
  const dimension = typeof size === 'number' ? `${size}px` : size;

  useEffect(() => setImageFailed(false), [avatarSrc]);

  return (
    <span
      className={`student-avatar${className ? ` ${className}` : ''}${!avatarSrc || imageFailed ? ' student-avatar-initials' : ''}`}
      style={{ '--avatar-size': dimension }}
      role="img"
      aria-label={`${name || email || 'Student'} profile`}
      title={name || email || 'Student'}
    >
      {avatarSrc && !imageFailed ? (
        <img src={avatarSrc} alt="" loading="lazy" decoding="async" onError={() => setImageFailed(true)} />
      ) : initialsFor(name, email)}
    </span>
  );
}
