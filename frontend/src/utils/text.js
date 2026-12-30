/** Small text helpers. */

/**
 * The label for a count, agreeing with it.
 *
 * Hard-coded plurals are fine until the number is 1, and then every
 * tile on the page says "1 Admins". Cheap to get right and it is the
 * kind of thing people notice immediately and quietly downgrade the
 * whole screen for.
 *
 *   plural(1, 'Admin')                    -> 'Admin'
 *   plural(3, 'Admin')                    -> 'Admins'
 *   plural(1, 'Pending request')          -> 'Pending request'
 *   plural(2, 'Company', 'Companies')     -> 'Companies'
 *
 * The second form exists because English does not always just add an s.
 */
export function plural(count, singular, many = `${singular}s`) {
  return count === 1 ? singular : many
}